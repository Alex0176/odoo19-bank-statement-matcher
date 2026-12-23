# Copyright 2026 Biricon IT Services GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl-3.0).
"""Journal entry from the posting voucher of a payroll office.

Salaries are paid net, the taxes and contributions go to three or four
offices. Booked from the bank alone, the net pay ends up as the salary and the
wage tax as an employer's cost. The voucher of the payroll run has it right:
gross salary and the employer's charges as expenses, everything owed on
clearing accounts. With that entry in the books, the payments only have to
clear those accounts, which booking rules do.
"""

import base64
import calendar
import io
import re
from datetime import date

from odoo import _, fields, models
from odoo.exceptions import UserError

MONTHS = {
    "januar": 1, "jänner": 1, "jaenner": 1, "january": 1, "februar": 2, "feber": 2, "february": 2,
    "märz": 3, "maerz": 3, "march": 3, "april": 4, "mai": 5, "may": 5, "juni": 6, "june": 6,
    "juli": 7, "july": 7, "august": 8, "september": 9, "oktober": 10, "october": 10,
    "november": 11, "dezember": 12, "december": 12,
}
PERIOD = re.compile(r"\b(%s)\s+(\d{4})\b" % "|".join(MONTHS), re.I)
ACCOUNT = re.compile(r"^\d{3,8}$")
AMOUNT = re.compile(r"^-?\d{1,3}(?:\.\d{3})*,\d{2}$")
ONE_LINE = re.compile(r"^(\d{3,8})\s+(.+?)\s+(-?\d{1,3}(?:\.\d{3})*,\d{2})$")
TITLES = ("buchungsbeleg", "posting voucher")


def _number(text):
    return float(text.replace(".", "").replace(",", "."))


def parse_voucher(pages):
    """Read ``(period, lines)`` from the text of the pages of a payroll PDF.

    ``period`` is the last day of the month the voucher is for, ``lines`` are
    ``(account code, name, amount)`` with debit positive and credit negative.
    Only pages titled as posting voucher count: the same file usually carries
    the journal of pay types too, which lists the same money a second time.
    """
    period, lines = None, []
    for page in pages:
        rows = [row.strip() for row in (page or "").splitlines() if row.strip()]
        if not any(row.lower().startswith(TITLES) for row in rows[:6]):
            continue
        found = PERIOD.search(" ".join(rows[:8]))
        if found and not period:
            month, year = MONTHS[found.group(1).lower()], int(found.group(2))
            period = date(year, month, calendar.monthrange(year, month)[1])
        code = name = None
        for row in rows:
            single = ONE_LINE.match(row)
            if single:
                lines.append((single.group(1), single.group(2), _number(single.group(3))))
                code = name = None
            elif ACCOUNT.match(row):
                code, name = row, None
            elif code and AMOUNT.match(row):
                lines.append((code, name or "", _number(row)))
                code = name = None
            elif code and name is None:
                name = row
            else:
                code = name = None
    return period, lines


class AccountStatementPayrollVoucherWizard(models.TransientModel):
    _name = "account.statement.payroll.voucher.wizard"
    _description = "Import Payroll Voucher"

    company_id = fields.Many2one(
        comodel_name="res.company", required=True, default=lambda self: self.env.company)
    voucher_file = fields.Binary(string="Voucher (PDF)", required=True)
    voucher_filename = fields.Char()
    journal_id = fields.Many2one(
        comodel_name="account.journal", required=True,
        domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
        default=lambda self: self.env["account.journal"].search(
            [("type", "=", "general"), ("company_id", "=", self.env.company.id)], limit=1),
    )
    date = fields.Date(
        string="Booking date",
        help="Empty: the last day of the month the voucher is for.")

    def _voucher_pages(self):
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(io.BytesIO(base64.b64decode(self.voucher_file)))
            return [page.extract_text() or "" for page in reader.pages]
        except Exception as error:  # a broken or encrypted file is the user's to replace
            raise UserError(_("The file could not be read as a PDF: %s", error)) from error

    def _voucher_account(self, code):
        mapped = self.env["account.statement.payroll.account"].search(
            [("company_id", "=", self.company_id.id), ("code", "=", code)], limit=1)
        if mapped:
            return mapped.account_id
        return self.env["account.account"].with_company(self.company_id).search(
            [("company_ids", "in", self.company_id.id), ("code", "=", code)], limit=1)

    def _voucher_move_vals(self, pages):
        """Values of the entry, or a UserError that says what is missing."""
        self.ensure_one()
        period, lines = parse_voucher(pages)
        if not lines:
            raise UserError(_(
                "No posting voucher found in the file: a page titled 'Buchungsbeleg' "
                "with account, name and amount per line is expected."))
        if abs(sum(amount for _code, _name, amount in lines)) > 0.005:
            raise UserError(_(
                "The voucher does not balance: debit and credit differ by %s.",
                "%.2f" % sum(amount for _code, _name, amount in lines)))
        booking_date = self.date or period
        if not booking_date:
            raise UserError(_("The voucher names no month; enter the booking date."))
        missing, values = [], []
        for code, name, amount in lines:
            account = self._voucher_account(code)
            if not account:
                missing.append("%s %s" % (code, name))
                continue
            values.append((0, 0, {
                "account_id": account.id,
                "name": ("%s %s" % (code, name)).strip(),
                "debit": amount if amount > 0 else 0.0,
                "credit": -amount if amount < 0 else 0.0,
            }))
        if missing:
            raise UserError(_(
                "These accounts of the voucher are not mapped to an account of the "
                "company (Accounting > Configuration > Payroll Voucher Accounts):\n%s",
                "\n".join(missing)))
        month = (period or booking_date).strftime("%m/%Y")
        reference = _("Payroll %s", month)
        # The reference is written in the language of whoever imported the voucher,
        # so a second import in another language has to find it all the same.
        known = {reference, "Payroll %s" % month} | {
            self.with_context(lang=code).env._("Payroll %s", month)
            for code, _name in self.env["res.lang"].get_installed()}
        if self.env["account.move"].search_count([
                ("company_id", "=", self.company_id.id), ("journal_id", "=", self.journal_id.id),
                ("ref", "in", list(known)), ("state", "!=", "cancel")]):
            raise UserError(_("%s is already booked in this journal.", reference))
        return {
            "move_type": "entry", "journal_id": self.journal_id.id, "date": booking_date,
            "ref": reference, "line_ids": values,
        }

    def action_import(self):
        self.ensure_one()
        move = self.env["account.move"].with_company(self.company_id).create(
            self._voucher_move_vals(self._voucher_pages()))
        self.env["ir.attachment"].create({
            "name": self.voucher_filename or "payroll_voucher.pdf", "datas": self.voucher_file,
            "res_model": "account.move", "res_id": move.id, "mimetype": "application/pdf"})
        return {
            "type": "ir.actions.act_window", "res_model": "account.move",
            "res_id": move.id, "view_mode": "form",
        }
