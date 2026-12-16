# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

"""Reconcile Mercury check deposits against the Payment Entry that recorded the check.

A customer's check is normally entered in ERPNext as a Payment Entry when it is
received, and shows up weeks later as a ``checkDeposit`` in Mercury. That Payment
Entry is the voucher the deposit belongs to. The auto-journal path knows nothing of
it: a check deposit that carried a GL code was booked as a *new* Journal Entry on
the coded account and reconciled against that instead, which both double-counts the
receipt (the Payment Entry stays open, its invoice paid and the cash booked twice)
and hides the Payment Entry from the Bank Reconciliation Tool.

So, before anything is auto-journaled, a check deposit is matched to an open Payment
Entry:

- exactly one Payment Entry with the same amount, the same check number and the same
  bank GL account, not yet cleared or allocated to a Bank Transaction: the deposit is
  reconciled against it (as core's own "Matched" reconciliation);
- any other open Payment Entry of that amount near the deposit date: the match is not
  certain, so nothing is booked and the deposit is left for the Bank Reconciliation
  Tool, which suggests those Payment Entries;
- none: the deposit goes on to the auto-journal path as before.

``repair_check_deposits`` unwinds the deposits already booked the wrong way:

	bench execute \\
		mercury_banking_integration.sync.check_deposits.repair_check_deposits --kwargs '{"dry_run": False}'
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

import frappe
from frappe.utils import add_days, flt, today

if TYPE_CHECKING:
	from mercury_banking_integration.client.models import MercuryTransaction

CHECK_DEPOSIT = "checkDeposit"
# A check is entered when it arrives and deposited some days later; a Payment Entry dated
# after the deposit is possible (back-dated bank statement import) but only just.
DAYS_BEFORE_DEPOSIT = 30
DAYS_AFTER_DEPOSIT = 7
SAVEPOINT = "mercury_check_deposit"
BT_FIELDS = ("name", "date", "bank_account", "deposit", "reference_number", "transaction_id")


def _bare(reference: str | None) -> str:
	"""A check number without padding: Mercury zero-pads, the printed check and the Payment Entry do not."""
	return (reference or "").strip().lstrip("0")


def _is_allocated(doctype: str, name: str) -> bool:
	"""Whether a live Bank Transaction already carries this voucher."""
	return bool(
		frappe.db.sql(
			"""
			select 1 from `tabBank Transaction Payments` payment
			join `tabBank Transaction` bt on bt.name = payment.parent
			where payment.payment_document = %s and payment.payment_entry = %s and bt.docstatus < 2
			limit 1
			""",
			(doctype, name),
		)
	)


def open_payment_entries(bt: frappe._dict) -> list[frappe._dict]:
	"""Payment Entries this check deposit could belong to (open, same amount, near its date)."""
	gl_account = frappe.db.get_value("Bank Account", bt.bank_account, "account")
	amount = flt(bt.deposit)
	if not gl_account or amount <= 0:
		return []
	deposited = cast("str", bt.date)
	candidates = cast(
		"list[frappe._dict]",
		frappe.get_all(
			"Payment Entry",
			filters={
				"docstatus": 1,
				"payment_type": "Receive",
				"paid_to": gl_account,
				"paid_amount": ("between", [amount - 0.005, amount + 0.005]),
				"clearance_date": ("is", "not set"),
				"posting_date": (
					"between",
					[add_days(deposited, -DAYS_BEFORE_DEPOSIT), add_days(deposited, DAYS_AFTER_DEPOSIT)],
				),
			},
			fields=["name", "reference_no", "party"],
			order_by="posting_date asc, name asc",
		),
	)
	return [entry for entry in candidates if not _is_allocated("Payment Entry", str(entry.name))]


def matching_payment_entry(bt: frappe._dict) -> tuple[str | None, bool]:
	"""``(payment_entry, has_candidates)``: the one certain match, and whether anything is open.

	The check number must match for a Payment Entry to be certain; two Payment Entries of
	one amount and number are not.
	"""
	candidates = open_payment_entries(bt)
	number = _bare(bt.reference_number)
	exact = [entry for entry in candidates if number and _bare(entry.reference_no) == number]
	return (str(exact[0].name) if len(exact) == 1 else None), bool(candidates)


def _bank_transaction(name: str) -> frappe._dict | None:
	return cast(
		"frappe._dict | None",
		frappe.db.get_value("Bank Transaction", name, [*BT_FIELDS, "transaction_type"], as_dict=True),
	)


def has_open_payment_entry(bank_transaction: str) -> bool:
	"""Whether a check deposit still has a Payment Entry waiting for it (no Journal Entry may be booked)."""
	bt = _bank_transaction(bank_transaction)
	return bool(bt and bt.transaction_type == CHECK_DEPOSIT and open_payment_entries(bt))


def _is_reconciled(name: str) -> bool:
	return bool(frappe.db.exists("Bank Transaction Payments", {"parent": name}))


def _reconcile(bt: frappe._dict, payment_entry: str) -> None:
	from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
		reconcile_vouchers,
	)

	user = cast(str, frappe.session.user)
	# core saves the Bank Transaction and the voucher with the session user's permissions, which a
	# webhook job (Guest) lacks
	frappe.set_user("Administrator")  # nosemgrep: frappe-setuser -- elevation for the booking only, see above
	try:
		reconcile_vouchers(
			str(bt.name),
			json.dumps(
				[
					{
						"payment_doctype": "Payment Entry",
						"payment_name": payment_entry,
						"amount": flt(bt.deposit),
					}
				]
			),
			is_new_voucher=False,
		)
	finally:
		frappe.set_user(user)  # nosemgrep: frappe-setuser -- restores the caller's user after the booking


def _unreconcile(bank_transaction: str) -> None:
	from erpnext.accounts.doctype.bank_transaction.bank_transaction import unreconcile_transaction

	user = cast(str, frappe.session.user)
	frappe.set_user("Administrator")  # nosemgrep: frappe-setuser -- the unreconcile only
	try:
		unreconcile_transaction(bank_transaction)
	finally:
		frappe.set_user(user)  # nosemgrep: frappe-setuser -- restores the caller's user


def reconcile_check_deposit(bank_transaction: str, txn: MercuryTransaction) -> str | None:
	"""Live-sync entry point: reconcile a posted check deposit with its Payment Entry.

	Returns the Payment Entry reconciled, or None when there is nothing certain to
	reconcile. A failure is logged and never raised into the sync loop; the deposit then
	stays unreconciled and ``has_open_payment_entry`` keeps the auto-journal from booking
	it, so it waits in the Bank Reconciliation Tool.
	"""
	if (txn.kind or "") != CHECK_DEPOSIT or not txn.is_posted:
		return None
	bt = _bank_transaction(bank_transaction)
	if not bt or _is_reconciled(bank_transaction):
		return None

	payment_entry, _has_candidates = matching_payment_entry(bt)
	if not payment_entry:
		return None

	frappe.db.savepoint(SAVEPOINT)
	try:
		_reconcile(bt, payment_entry)
	except frappe.QueryDeadlockError, frappe.QueryTimeoutError:
		raise  # the whole transaction is already gone; the next sync re-reads the deposit
	except Exception:
		frappe.db.rollback(save_point=SAVEPOINT)
		frappe.log_error(
			title=f"Mercury check deposit reconcile failed for {bank_transaction}",
			reference_doctype="Bank Transaction",
			reference_name=bank_transaction,
		)
		return None
	return payment_entry


def reconcile_open_check_deposits(days: int = 90) -> list[str]:
	"""Reconcile synced check deposits whose Payment Entry was entered after the deposit synced.

	The live path only sees a deposit as it syncs; a Payment Entry recorded later would
	wait for someone to find it in the Bank Reconciliation Tool. Needs no call to Mercury.
	Returns the Bank Transactions reconciled.
	"""
	rows = cast(
		"list[frappe._dict]",
		frappe.db.sql(
			"""
			select bt.name, bt.date, bt.bank_account, bt.deposit, bt.reference_number, bt.transaction_id
			from `tabBank Transaction` bt
			join `tabBank Account` ba on ba.name = bt.bank_account
			where bt.docstatus = 1 and bt.transaction_type = %(kind)s and bt.deposit > 0
				and ifnull(ba.mercury_account_id, '') != ''
				and bt.date >= %(since)s
				and not exists (select 1 from `tabBank Transaction Payments` p where p.parent = bt.name)
			order by bt.date, bt.name
			""",
			{"kind": CHECK_DEPOSIT, "since": add_days(today(), -abs(days))},
			as_dict=True,
		),
	)
	reconciled: list[str] = []
	for bt in rows:
		payment_entry, _has_candidates = matching_payment_entry(bt)
		if not payment_entry:
			continue
		frappe.db.savepoint(SAVEPOINT)
		try:
			_reconcile(bt, payment_entry)
		except frappe.QueryDeadlockError, frappe.QueryTimeoutError:
			raise
		except Exception:
			frappe.db.rollback(save_point=SAVEPOINT)
			frappe.log_error(
				title=f"Mercury check deposit reconcile failed for {bt.name}",
				reference_doctype="Bank Transaction",
				reference_name=str(bt.name),
			)
			continue
		reconciled.append(str(bt.name))
	return reconciled


def repair_check_deposits(dry_run: bool = True) -> dict:
	"""Move check deposits booked on an auto Journal Entry onto the Payment Entry they belong to.

	A deposit qualifies when its only reconciliation is a Journal Entry that the
	auto-journal created for it (``cheque_no`` = the Mercury id, reconciliation type
	"Voucher Created") and exactly one open Payment Entry matches it by amount and check
	number. The Journal Entry is cancelled through core's unreconcile and the deposit is
	reconciled against the Payment Entry. A deposit with several open Payment Entries, or
	none certain, is reported and left alone. Idempotent; dry-run by default.
	"""
	rows = cast(
		"list[frappe._dict]",
		frappe.db.sql(
			"""
			select bt.name, bt.date, bt.bank_account, bt.deposit, bt.reference_number, bt.transaction_id,
				bt.transaction_type, payment.payment_entry as journal_entry
			from `tabBank Transaction` bt
			join `tabBank Transaction Payments` payment on payment.parent = bt.name
			join `tabJournal Entry` je on je.name = payment.payment_entry
			where bt.docstatus = 1 and bt.transaction_type = %(kind)s
				and payment.payment_document = 'Journal Entry'
				and payment.reconciliation_type = 'Voucher Created'
				and je.docstatus = 1 and je.cheque_no = bt.transaction_id
				and (select count(*) from `tabBank Transaction Payments` every where every.parent = bt.name) = 1
			order by bt.date, bt.name
			""",
			{"kind": CHECK_DEPOSIT},
			as_dict=True,
		),
	)

	moved: list[dict[str, str]] = []
	needs_review: list[str] = []
	failed: list[str] = []
	for bt in rows:
		payment_entry, has_candidates = matching_payment_entry(bt)
		if not payment_entry:
			if has_candidates:
				needs_review.append(str(bt.name))
			continue
		moved.append(
			{
				"bank_transaction": str(bt.name),
				"payment_entry": payment_entry,
				"journal_entry_cancelled": str(bt.journal_entry),
			}
		)
		if dry_run:
			continue
		frappe.db.savepoint(SAVEPOINT)
		try:
			_unreconcile(str(bt.name))  # cancels the Journal Entry it created
			_reconcile(bt, payment_entry)
		except Exception:
			frappe.db.rollback(save_point=SAVEPOINT)
			frappe.log_error(title=f"Mercury check deposit repair failed for {bt.name}")
			failed.append(str(bt.name))
			moved.pop()

	return {"dry_run": dry_run, "moved": moved, "needs_review": needs_review, "failed": failed}
