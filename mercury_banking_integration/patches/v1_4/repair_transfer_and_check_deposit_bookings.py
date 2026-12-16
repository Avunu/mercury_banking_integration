# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

"""Undo the bookings two sync bugs got wrong.

- Internal transfers booked twice at once (``sync/transfers.py``) left a Journal Entry
  that no Bank Transaction owns next to the copy that both legs reconcile against; the
  orphan double-counts the transfer and is cancelled.
- Check deposits the auto-journal booked as a new Journal Entry although a Payment Entry
  recorded the check (``sync/check_deposits.py``) are moved onto that Payment Entry.

Whatever neither repair could settle on its own lands in the Error Log.
"""

from __future__ import annotations

import json

import frappe

from mercury_banking_integration.sync.check_deposits import repair_check_deposits
from mercury_banking_integration.sync.duplicates import remove_orphan_journal_entries


def execute() -> None:
	orphans = remove_orphan_journal_entries(dry_run=False)
	deposits = repair_check_deposits(dry_run=False)
	if orphans["needs_review"] or orphans["failed"] or deposits["needs_review"] or deposits["failed"]:
		frappe.log_error(
			title="Mercury booking repairs need review",
			message=json.dumps(
				{"orphan_journals": orphans, "check_deposits": deposits}, indent=1, default=str
			),
		)
