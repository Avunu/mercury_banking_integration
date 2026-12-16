# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

"""Auto-reconcile Mercury ``internalTransfer`` pairs.

Every money movement between two Mercury accounts posts as *two* independent
Bank Transactions — a withdrawal on the source account and a deposit on the
destination — each with its own Mercury transaction id, synced by whichever
account's job runs. This module books the single accounting voucher that ties
them together: a ``voucher_type = "Bank Entry"`` Journal Entry crediting the
source bank GL account and debiting the destination bank GL account, reconciled
to the Bank Transaction on *each* side.

Pairing is deterministic. Mercury does **not** populate ``relatedTransactions``
for transfers, but each side's ``counterparty_name`` is the *other* account's
nickname ending in its last four account-number digits (e.g. "Mercury Checking
••4101"); that pins the exact counter account (removing same-amount/same-day
cross-account ambiguity), and the counter side is then the lone unreconciled
``internalTransfer`` on that account that names this side's account back, with
the opposite direction, equal amount, and same date. A leg that stays ambiguous
is flagged with a comment and alerted once, not on every re-sync.

The heavy lifting reuses the core bank-reconciliation primitives
(``create_journal_entry_bts`` books the two-leg JE and reconciles the first
side with ``is_new_voucher=True``; ``reconcile_vouchers`` reconciles the mirror
side with ``is_new_voucher=False``) — the same primary/mirror shape as ERPNext's
own ``create_internal_transfer`` (bank_reconciliation_tool.py:507), and the JE
only clears once *both* bank legs are allocated (bank_transaction.py:417).

Idempotency: the money-out side's Mercury transaction id is the canonical
``cheque_no`` — both sides derive the same key, so a submitted Journal Entry
with that ``cheque_no`` means the pair is already booked.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, cast

import frappe
from frappe import _
from frappe.utils import flt
from frappe.utils.synchronization import filelock

from mercury_banking_integration.sync.client_factory import get_settings
from mercury_banking_integration.utils.alerts import notify_failure

if TYPE_CHECKING:
	from erpnext.accounts.doctype.journal_entry.journal_entry import JournalEntry  # frappe-vulture:ignore

	from mercury_banking_integration.client.models import MercuryTransaction

UUID_SQL = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
COUNTER_DATE_WINDOW_DAYS = 3
SAVEPOINT = "mercury_transfer"
TRANSFER_LOCK = "mercury_transfer_booking"
TRANSFER_LOCK_TIMEOUT = 60
BT_FIELDS = ("name", "date", "bank_account", "deposit", "withdrawal", "bank_party_name", "transaction_id")
AMBIGUOUS_NOTE = (
	"Not auto-reconciled: more than one Mercury internal transfer matches as the counter-side."
	" Reconcile it manually."
)

# The opposite leg on the counter account: same amount in the other direction, within
# the date window. One statement per direction, so no SQL is assembled at run time.
COUNTER_DEPOSIT_SQL = """
	select name, date, bank_account, deposit, withdrawal, bank_party_name, transaction_id
	from `tabBank Transaction`
	where docstatus = 1 and transaction_type = 'internalTransfer'
		and bank_account = %(account)s and name != %(self)s
		and transaction_id regexp %(uuid)s
		and abs(deposit - %(amount)s) < 0.005
		and deposit > 0
		and abs(datediff(date, %(date)s)) <= %(window)s
"""
COUNTER_WITHDRAWAL_SQL = """
	select name, date, bank_account, deposit, withdrawal, bank_party_name, transaction_id
	from `tabBank Transaction`
	where docstatus = 1 and transaction_type = 'internalTransfer'
		and bank_account = %(account)s and name != %(self)s
		and transaction_id regexp %(uuid)s
		and abs(withdrawal - %(amount)s) < 0.005
		and withdrawal > 0
		and abs(datediff(date, %(date)s)) <= %(window)s
"""


def _last4(value: str | None) -> str | None:
	"""Trailing four digits of a Mercury account nickname / account number."""
	digits = re.sub(r"\D", "", value or "")
	return digits[-4:] if len(digits) >= 4 else None


def _account_by_last4() -> dict[str, frappe._dict]:
	"""{last4: {bank_account, gl_account}} for every mapped Mercury Bank Account."""
	mapping: dict[str, frappe._dict] = {}
	for row in frappe.get_all(
		"Bank Account",
		filters={"mercury_account_id": ("!=", "")},
		fields=["name", "account", "bank_account_no"],
	):
		key = _last4(row.bank_account_no)
		if key:
			mapping[key] = frappe._dict(bank_account=row.name, gl_account=row.account)
	return mapping


def _is_reconciled(name: str) -> bool:
	return bool(frappe.db.exists("Bank Transaction Payments", {"parent": name}))


def _find_counter_side(
	bt: frappe._dict, accounts: dict[str, frappe._dict]
) -> tuple[frappe._dict | None, str]:
	"""Locate the opposite leg of an internal transfer.

	Returns ``(counter_bt, reason)``. ``counter_bt`` is None when the pair can't
	be safely resolved; ``reason`` is one of ``ok`` / ``no-counter-account`` /
	``pending`` (other side not synced yet — retry later) / ``ambiguous``.
	"""
	counter_key = _last4(bt.bank_party_name)
	counter = accounts.get(counter_key) if counter_key else None
	if not counter:
		return None, "no-counter-account"
	own_key = next(
		(key for key, account in accounts.items() if account.bank_account == bt.bank_account), None
	)

	want_deposit = flt(bt.withdrawal) > 0  # if this side paid out, the other received
	amount = flt(bt.withdrawal) or flt(bt.deposit)

	candidates = cast(
		"list[frappe._dict]",
		frappe.db.sql(
			COUNTER_DEPOSIT_SQL if want_deposit else COUNTER_WITHDRAWAL_SQL,
			{
				"account": counter.bank_account,
				"self": bt.name,
				"uuid": UUID_SQL,
				"amount": amount,
				"date": bt.date,
				"window": COUNTER_DATE_WINDOW_DAYS,
			},
			as_dict=True,
		),
	)
	# the counter leg names this leg's account back: a same-amount transfer into the
	# counter account from a third account is not this one's other side
	candidates = [c for c in candidates if _last4(c.bank_party_name) == own_key]
	if not candidates:
		return None, "pending"
	if len(candidates) > 1:
		# a leg already booked into another pair is out of the running
		candidates = [c for c in candidates if not _is_reconciled(str(c.name))] or candidates
	if len(candidates) > 1:
		exact = [c for c in candidates if str(c.date) == str(bt.date)]
		if len(exact) != 1:
			return None, "ambiguous"
		candidates = exact
	return candidates[0], "ok"


def _book_transfer(out_bt: frappe._dict, in_bt: frappe._dict, in_gl: str) -> str | None:
	"""Create the Bank Entry JE and reconcile both sides. Returns the JE name."""
	from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
		create_journal_entry_bts,
		reconcile_vouchers,
	)

	canonical = out_bt.transaction_id
	posting_date = str(out_bt.date)

	user = cast(str, frappe.session.user)
	# Runs from the sync jobs and bench execute. erpnext's create_journal_entry_bts and
	# reconcile_vouchers insert and save with the session user's permissions, which a
	# webhook job (Guest) lacks, so book as Administrator and restore in finally.
	frappe.set_user("Administrator")  # nosemgrep: frappe-setuser -- elevation for the booking only, see above
	try:
		# books the two-leg "Bank Entry" JE (source GL credited, destination GL
		# debited) and reconciles the money-out side (is_new_voucher=True)
		create_journal_entry_bts(
			bank_transaction_name=str(out_bt.name),
			reference_number=canonical,
			reference_date=posting_date,
			posting_date=posting_date,
			entry_type="Bank Entry",
			second_account=in_gl,
		)
		journal_entry = cast(
			"str | None",
			frappe.db.get_value("Journal Entry", {"cheque_no": canonical, "docstatus": 1}),
		)
		if not journal_entry:
			raise RuntimeError("Journal Entry was not created")

		# reconcile the mirror (money-in) side against the same JE's other bank leg
		reconcile_vouchers(
			str(in_bt.name),
			json.dumps(
				[
					{
						"payment_doctype": "Journal Entry",
						"payment_name": journal_entry,
						"amount": flt(in_bt.deposit),
					}
				]
			),
			is_new_voucher=False,
		)
	finally:
		frappe.set_user(user)  # nosemgrep: frappe-setuser -- restores the caller's user after the booking

	cast("JournalEntry", frappe.get_doc("Journal Entry", journal_entry)).add_comment(
		"Comment",
		text=f"Mercury internal transfer: {out_bt.bank_account} → {in_bt.bank_account}"
		f" (out {out_bt.transaction_id}, in {in_bt.transaction_id}).",
	)
	return journal_entry


def _resolve_pair(bt: frappe._dict, accounts: dict[str, frappe._dict]) -> frappe._dict:
	"""Pair one leg with its counter-side and say what booking it would do.

	``status`` is ``would-book`` when the pair is free to book, otherwise why it is not
	(``pending``, ``ambiguous``, ``already-booked``, ...).
	"""
	counter, reason = _find_counter_side(bt, accounts)
	if reason != "ok" or counter is None:
		return frappe._dict(status=reason, bank_transaction=bt.name)

	# orient: which leg is money-out (withdrawal) vs money-in (deposit)
	out_bt, in_bt = (bt, counter) if flt(bt.withdrawal) > 0 else (counter, bt)
	canonical = out_bt.transaction_id

	if frappe.db.exists("Journal Entry", {"cheque_no": canonical, "docstatus": 1}):
		return frappe._dict(status="already-booked", out=out_bt.name, into=in_bt.name)
	if _is_reconciled(str(out_bt.name)) or _is_reconciled(str(in_bt.name)):
		return frappe._dict(status="side-already-reconciled", out=out_bt.name, into=in_bt.name)

	return frappe._dict(
		status="would-book",
		out_bt=out_bt,
		in_bt=in_bt,
		out=out_bt.name,
		into=in_bt.name,
		amount=flt(out_bt.withdrawal),
		date=str(out_bt.date),
		reference=canonical,
	)


def _reconcile_pair(
	bt: frappe._dict, accounts: dict[str, frappe._dict], dry_run: bool = False
) -> frappe._dict:
	"""Resolve and (unless dry-run) book the transfer for one Bank Transaction leg.

	Both legs of a transfer are synced by separate jobs, and each job finds the other
	leg and tries to book the pair. Everything from finding the counter-side to the
	commit therefore runs under one lock, on a fresh database snapshot, and the booking
	is committed before the lock is released. Without that, a job that waited for the
	lock still read the world as it was before the winner booked: it saw nothing booked,
	booked the pair a second time, and its reconciliation replaced the winner's, leaving
	the first Journal Entry submitted but tied to neither leg.
	"""
	if dry_run:
		result = _resolve_pair(bt, accounts)
		result.pop("out_bt", None)
		result.pop("in_bt", None)
		return result

	# publish this job's own work (the leg it just inserted) so the job holding the lock
	# can see it, and so no row lock is held while waiting. The next read after the commit
	# opens the snapshot, and that read happens inside the lock.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- fresh snapshot under the lock, see the docstring
	with filelock(TRANSFER_LOCK, timeout=TRANSFER_LOCK_TIMEOUT):
		result = _resolve_pair(bt, accounts)
		if result.status != "would-book":
			return result

		out_bt, in_bt = result.pop("out_bt"), result.pop("in_bt")
		in_gl = cast("str", frappe.db.get_value("Bank Account", in_bt.bank_account, "account"))
		frappe.db.savepoint(SAVEPOINT)
		try:
			result.journal_entry = _book_transfer(out_bt, in_bt, in_gl)
		except frappe.QueryDeadlockError, frappe.QueryTimeoutError:
			raise  # the whole transaction is already gone, see reconcile_internal_transfer
		except Exception:
			# the Journal Entry is submitted before the two legs are reconciled: undo it,
			# or a failed second reconcile leaves a booked entry that no Bank Transaction owns
			frappe.db.rollback(save_point=SAVEPOINT)
			raise
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- publish the booking before the lock is released
	result.status = "booked"
	return result


def reconcile_internal_transfer(bank_transaction: str, txn: MercuryTransaction) -> str | None:
	"""Live-sync entry point: reconcile the transfer this Bank Transaction belongs to.

	No-op unless it's a posted internal transfer and the feature is enabled. The
	first side to sync finds no counter yet (``pending``) and defers; the second
	side books the JE and reconciles both. Booking failures alert and never raise into
	the sync loop; a database deadlock or lock timeout does raise (see below).
	"""
	if (txn.kind or "") != "internalTransfer" or not txn.is_posted:
		return None
	settings = get_settings()
	if not (settings.enabled and settings.auto_reconcile_transfers):
		return None
	if _is_reconciled(bank_transaction):
		return None

	bt = cast(
		"frappe._dict | None",
		frappe.db.get_value("Bank Transaction", bank_transaction, list(BT_FIELDS), as_dict=True),
	)
	if not bt:
		return None

	try:
		result = _reconcile_pair(bt, _account_by_last4())
	except frappe.QueryDeadlockError, frappe.QueryTimeoutError:
		# InnoDB rolls back the *whole* transaction when it picks a deadlock victim, which
		# here includes the Bank Transaction this leg was just inserted as. Swallowing it
		# would carry on, commit and mark the event Completed with the leg gone, and send
		# a "reconcile manually" alert for something a retry fixes. Let it fail the job:
		# the next event or the hourly account sync re-reads the leg and books it.
		raise
	except Exception:
		frappe.log_error(
			title=f"Mercury transfer reconcile failed for {bank_transaction}",
			reference_doctype="Bank Transaction",
			reference_name=bank_transaction,
		)
		notify_failure(
			f"Internal transfer auto-reconcile failed for {bank_transaction}",
			f"Mercury transfer <b>{txn.id}</b> could not be auto-reconciled into a Bank Entry."
			" See the error log; reconcile it manually.",
			reference_doctype="Bank Transaction",
			reference_name=bank_transaction,
		)
		return None

	# the hourly sync re-reads this leg for days: flag it on the Bank Transaction and alert once
	if result.status == "ambiguous" and not frappe.db.exists(
		"Comment",
		{
			"reference_doctype": "Bank Transaction",
			"reference_name": bank_transaction,
			"content": AMBIGUOUS_NOTE,
		},
	):
		frappe.get_doc("Bank Transaction", bank_transaction).add_comment("Comment", text=AMBIGUOUS_NOTE)
		notify_failure(
			f"Ambiguous internal transfer for {bank_transaction}",
			f"Mercury transfer <b>{txn.id}</b> has more than one candidate counter-side."
			" Reconcile it manually.",
			reference_doctype="Bank Transaction",
			reference_name=bank_transaction,
		)
	return result.get("journal_entry")


def reconcile_existing_transfers(dry_run: bool = True) -> dict:
	"""Backfill: reconcile every already-synced internal-transfer pair in the DB.

	Idempotent and safe to re-run — booked/half-touched pairs are skipped. Each
	pair surfaces from both legs, so counts are de-duplicated on the canonical
	(money-out) reference.

	bench execute \\
		mercury_banking_integration.sync.transfers.reconcile_existing_transfers --kwargs '{"dry_run": false}'
	"""
	settings = get_settings()
	if not dry_run and not (settings.enabled and settings.auto_reconcile_transfers):
		frappe.throw(_("Enable Mercury Settings → Auto Reconcile Internal Transfers before applying"))

	accounts = _account_by_last4()
	rows = cast(
		"list[frappe._dict]",
		frappe.db.sql(
			"""
			select name, date, bank_account, deposit, withdrawal, bank_party_name, transaction_id
			from `tabBank Transaction`
			where docstatus = 1 and transaction_type = 'internalTransfer'
				and transaction_id regexp %(uuid)s
			order by date, name
			""",
			{"uuid": UUID_SQL},
			as_dict=True,
		),
	)

	booked: list[frappe._dict] = []
	would_book: list[frappe._dict] = []
	side_already_reconciled: list[str] = []
	pending: list[str] = []
	no_counter_account: list[str] = []
	ambiguous: list[str] = []
	failed: list[str] = []
	already_booked = 0
	seen: set[str] = set()
	for bt in rows:
		try:
			result = _reconcile_pair(bt, accounts, dry_run=dry_run)
		except Exception:
			frappe.log_error(title=f"Mercury transfer backfill failed for {bt.name}")
			failed.append(str(bt.name))
			continue

		if result.status in ("would-book", "booked", "already-booked", "side-already-reconciled"):
			key = str(result.reference if result.status in ("would-book", "booked") else result.out)
			if key in seen:
				continue
			seen.add(key)

		if result.status == "would-book":
			would_book.append(result)
		elif result.status == "booked":
			booked.append(result)
		elif result.status == "already-booked":
			already_booked += 1
		elif result.status == "side-already-reconciled":
			side_already_reconciled.append(f"{result.out}/{result.into}")
		elif result.status == "pending":
			pending.append(str(bt.name))
		elif result.status == "no-counter-account":
			no_counter_account.append(f"{bt.name} ({bt.bank_party_name})")
		elif result.status == "ambiguous":
			ambiguous.append(str(bt.name))

	return {
		"dry_run": dry_run,
		"pairs_booked": len(booked),
		"pairs_would_book": len(would_book),
		"already_booked": already_booked,
		"side_already_reconciled": side_already_reconciled,
		"pending_unsynced_counter": len(pending),
		"no_counter_account": no_counter_account,
		"ambiguous": ambiguous,
		"failed": failed,
		"detail": would_book or booked,
	}
