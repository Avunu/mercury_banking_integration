# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

"""Check deposits reconciled with the Payment Entry that recorded the check, Mercury API mocked."""

from __future__ import annotations

from typing import Any, cast

import frappe

from mercury_banking_integration.client.models import MercuryTransaction
from mercury_banking_integration.sync import auto_journal, check_deposits, transactions
from mercury_banking_integration.tests.utils import (
	MercuryTestCase,
	make_customer_payment,
	transaction_payload,
	uuid,
)

EXPENSE = "Administrative Expenses"


def deposit(**overrides: Any) -> dict[str, Any]:
	"""A posted, GL-coded check deposit of 125.50, check number 123 (Mercury zero-pads it)."""
	payload = {
		"amount": 125.5,
		"kind": "checkDeposit",
		"checkNumber": "000123",
		"counterpartyName": "Test Customer",
		"glAllocations": [{"glCodeName": EXPENSE, "amount": 125.5}],
		**overrides,
	}
	return transaction_payload(**payload)


def check_received(**values: Any) -> str:
	"""The customer's check entered as a Payment Entry a day before it posted (2026-07-02)."""
	return make_customer_payment(posting_date="2026-07-01", reference_date="2026-07-01", **values)


class TestCheckDeposits(MercuryTestCase):
	def setUp(self) -> None:
		super().setUp()
		self.configure(enable_auto_journal=1, require_attachment=0)
		self.notify = self._patch("mercury_banking_integration.sync.auto_journal.notify_failure")

	def sync(self, payload: dict[str, Any]) -> str:
		self.api.replace("GET", f"transaction/{payload['id']}", payload)
		return cast("str", transactions.upsert_transaction(MercuryTransaction.model_validate(payload)))

	@staticmethod
	def journal_for(transaction_id: str) -> str | None:
		return cast(
			"str | None", frappe.db.get_value("Journal Entry", {"cheque_no": transaction_id, "docstatus": 1})
		)

	@staticmethod
	def vouchers(bank_transaction: str) -> list[tuple[str, str, str]]:
		return [
			(row.payment_document, row.payment_entry, row.reconciliation_type)
			for row in frappe.get_all(
				"Bank Transaction Payments",
				filters={"parent": bank_transaction},
				fields=["payment_document", "payment_entry", "reconciliation_type"],
			)
		]

	def test_a_coded_deposit_reconciles_with_its_payment_entry_not_a_new_journal(self):
		payment_entry = check_received()
		bank_transaction = self.sync(deposit())

		self.assertEqual(self.vouchers(bank_transaction), [("Payment Entry", payment_entry, "Matched")])
		self.assertIsNone(self.journal_for(uuid(1)))
		self.assertEqual(frappe.db.get_value("Bank Transaction", bank_transaction, "status"), "Reconciled")
		self.assertTrue(frappe.db.get_value("Payment Entry", payment_entry, "clearance_date"))
		self.notify.assert_not_called()

	def test_a_deposit_excluded_from_mercury_accounting_still_reconciles_with_its_payment_entry(self):
		# excluded means "don't book it", not "the money did not arrive"
		payment_entry = check_received()
		bank_transaction = self.sync(deposit(accountingStatus={"status": "excluded"}))
		self.assertEqual(self.vouchers(bank_transaction), [("Payment Entry", payment_entry, "Matched")])
		self.assertIsNone(self.journal_for(uuid(1)))

	def test_an_excluded_deposit_with_no_payment_entry_is_not_booked(self):
		bank_transaction = self.sync(deposit(accountingStatus={"status": "excluded"}))
		self.assertEqual(self.vouchers(bank_transaction), [])
		self.assertIsNone(self.journal_for(uuid(1)))

	def test_a_deposit_with_no_payment_entry_is_journaled_as_before(self):
		bank_transaction = self.sync(deposit())
		journal_entry = self.journal_for(uuid(1))
		self.assertTrue(journal_entry)
		self.assertEqual(
			self.vouchers(bank_transaction), [("Journal Entry", journal_entry, "Voucher Created")]
		)

	def test_a_payment_entry_with_another_check_number_blocks_the_journal_and_is_left_alone(self):
		payment_entry = check_received(reference_no="999")
		bank_transaction = self.sync(deposit())
		self.assertEqual(self.vouchers(bank_transaction), [])
		self.assertIsNone(self.journal_for(uuid(1)))
		self.assertFalse(frappe.db.get_value("Payment Entry", payment_entry, "clearance_date"))

	def test_two_payment_entries_for_one_check_are_not_guessed_between(self):
		check_received()
		check_received()
		bank_transaction = self.sync(deposit())
		self.assertEqual(self.vouchers(bank_transaction), [])
		self.assertIsNone(self.journal_for(uuid(1)))

	def test_a_payment_entry_already_on_another_deposit_is_not_taken_twice(self):
		payment_entry = check_received()
		first = self.sync(deposit())
		second = self.sync(deposit(id=uuid(2), glAllocations=[]))
		self.assertEqual(self.vouchers(first), [("Payment Entry", payment_entry, "Matched")])
		self.assertEqual(self.vouchers(second), [])

	def test_only_check_deposits_look_for_a_payment_entry(self):
		check_received()
		bank_transaction = self.sync(deposit(kind="incomingDomesticWire"))
		self.assertEqual(self.vouchers(bank_transaction)[0][0], "Journal Entry")

	def test_a_payment_entry_entered_after_the_deposit_synced_is_reconciled_by_the_daily_sweep(self):
		bank_transaction = self.sync(deposit(glAllocations=[]))
		self.assertEqual(self.vouchers(bank_transaction), [])
		payment_entry = check_received()

		self.assertEqual(check_deposits.reconcile_open_check_deposits(days=365), [bank_transaction])
		self.assertEqual(self.vouchers(bank_transaction), [("Payment Entry", payment_entry, "Matched")])
		self.assertEqual(check_deposits.reconcile_open_check_deposits(days=365), [])

	def test_a_failed_reconcile_is_logged_and_leaves_the_deposit_for_review(self):
		check_received()
		self._patch(
			"erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.reconcile_vouchers",
			side_effect=RuntimeError("closed period"),
		)
		log_error = self._patch("frappe.log_error")
		bank_transaction = self.sync(deposit())
		log_error.assert_called_once()
		self.assertEqual(self.vouchers(bank_transaction), [])
		self.assertIsNone(self.journal_for(uuid(1)))  # the Payment Entry is still waiting for it

	def test_the_gate_only_blocks_while_a_payment_entry_is_open(self):
		bank_transaction = self.sync(deposit())  # no Payment Entry yet: journaled
		self.assertFalse(check_deposits.has_open_payment_entry(bank_transaction))
		self.assertIsNone(
			auto_journal.evaluate(bank_transaction, MercuryTransaction.model_validate(deposit()))
		)


class TestCheckDepositRepair(MercuryTestCase):
	"""Deposits the auto-journal booked as a new Journal Entry although a Payment Entry held the check."""

	def setUp(self) -> None:
		super().setUp()
		self.configure(enable_auto_journal=1, require_attachment=0)
		self.notify = self._patch("mercury_banking_integration.sync.auto_journal.notify_failure")

	def booked_on_a_journal(self, transaction_id: int = 1, **payload: Any) -> tuple[str, str]:
		"""The old behaviour: the deposit synced, and was journaled before the Payment Entry existed."""
		data = deposit(id=uuid(transaction_id), **payload)
		self.api.replace("GET", f"transaction/{data['id']}", data)
		bank_transaction = cast(
			"str", transactions.upsert_transaction(MercuryTransaction.model_validate(data))
		)
		journal_entry = cast(
			"str", frappe.db.get_value("Journal Entry", {"cheque_no": data["id"], "docstatus": 1})
		)
		self.assertTrue(journal_entry)
		return bank_transaction, journal_entry

	def test_the_deposit_moves_from_its_journal_to_the_payment_entry(self):
		bank_transaction, journal_entry = self.booked_on_a_journal()
		payment_entry = check_received()

		dry = check_deposits.repair_check_deposits()
		self.assertEqual(
			dry["moved"],
			[
				{
					"bank_transaction": bank_transaction,
					"payment_entry": payment_entry,
					"journal_entry_cancelled": journal_entry,
				}
			],
		)
		self.assertEqual(frappe.db.get_value("Journal Entry", journal_entry, "docstatus"), 1)

		report = check_deposits.repair_check_deposits(dry_run=False)
		self.assertEqual(report["failed"], [])
		self.assertEqual(frappe.db.get_value("Journal Entry", journal_entry, "docstatus"), 2)
		self.assertEqual(
			frappe.get_all(
				"Bank Transaction Payments",
				filters={"parent": bank_transaction},
				fields=["payment_document", "payment_entry"],
			),
			[frappe._dict(payment_document="Payment Entry", payment_entry=payment_entry)],
		)
		self.assertEqual(frappe.db.get_value("Bank Transaction", bank_transaction, "status"), "Reconciled")
		self.assertTrue(frappe.db.get_value("Payment Entry", payment_entry, "clearance_date"))
		self.assertEqual(check_deposits.repair_check_deposits()["moved"], [])

	def test_an_ambiguous_deposit_is_reported_and_left_on_its_journal(self):
		bank_transaction, journal_entry = self.booked_on_a_journal()
		check_received(reference_no="999")

		report = check_deposits.repair_check_deposits(dry_run=False)
		self.assertEqual(report["moved"], [])
		self.assertEqual(report["needs_review"], [bank_transaction])
		self.assertEqual(frappe.db.get_value("Journal Entry", journal_entry, "docstatus"), 1)

	def test_a_deposit_with_no_payment_entry_is_left_alone(self):
		_bank_transaction, journal_entry = self.booked_on_a_journal()
		report = check_deposits.repair_check_deposits(dry_run=False)
		self.assertEqual((report["moved"], report["needs_review"]), ([], []))
		self.assertEqual(frappe.db.get_value("Journal Entry", journal_entry, "docstatus"), 1)

	def test_a_failure_restores_the_deposit_to_its_journal(self):
		bank_transaction, journal_entry = self.booked_on_a_journal()
		check_received()
		self._patch(
			"mercury_banking_integration.sync.check_deposits._reconcile",
			side_effect=RuntimeError("closed period"),
		)
		self._patch("frappe.log_error")
		report = check_deposits.repair_check_deposits(dry_run=False)
		self.assertEqual((report["moved"], report["failed"]), ([], [bank_transaction]))
		self.assertEqual(frappe.db.get_value("Journal Entry", journal_entry, "docstatus"), 1)
		self.assertEqual([row[0] for row in TestCheckDeposits.vouchers(bank_transaction)], ["Journal Entry"])
