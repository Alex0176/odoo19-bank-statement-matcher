# Copyright 2026 Biricon IT Services GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl-3.0).
from odoo.exceptions import UserError
from odoo.tests.common import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..wizard.payroll_voucher_wizard import parse_voucher

JOURNAL_PAGE = (".\n23.12.2026\nLohnartenjournal\nDezember 2026 Seite:1\n1000\nGehalt\n1.000,00\n62000\nS\n"
                "9470\nLSt lfd\n-150,00\n35400\nH\n 1.000,00\nGesamtsumme  1.000,00")
VOUCHER_PAGE = (".\n23.12.2026\nBuchungsbeleg\nDezember 2026 Seite:2\nFirma: 4711Example Ltd\n"
                "Konto Name Menge Soll Haben Aufr-M. Steuer\n35400\nVerr. Lohnsteuer\n-150,00\n"
                "35410\nVerr. Dienstgeberbeitrag\n-39,00\n36400\nVerr. Löhne u. Gehälter\n-850,00\n"
                "62000\nGehälter\n1.000,00\n66210\nDB (Angestellter)\n39,00\n"
                " 1.039,00  -1.039,00\nGesamtsumme  1.039,00  -1.039,00")


@tagged("post_install", "-at_install")
class TestPayroll(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.journal = cls.env["account.journal"].create({"name": "Pay bank", "type": "bank", "code": "PAYB"})
        account = lambda code, name, kind: cls.env["account.account"].create(
            {"name": name, "code": code, "account_type": kind})
        cls.wage_tax = account("354099", "Wage tax owed", "liability_current")
        cls.db = account("354199", "DB owed", "liability_current")
        cls.dz = account("354299", "DZ owed", "liability_current")
        cls.net = account("364099", "Net pay owed", "liability_current")
        cls.salaries = account("620099", "Salaries", "expense")
        cls.charges = account("666099", "Payroll charges", "expense")
        cls.rule = cls.env["account.statement.booking.rule"].create({
            "name": "Payroll taxes", "direction": "out", "keywords": "tax office",
            "account_id": cls.wage_tax.id, "auto_apply": True,
            "split_ids": [(0, 0, {"code": "L", "account_id": cls.wage_tax.id}),
                          (0, 0, {"code": "db", "account_id": cls.db.id}),
                          (0, 0, {"code": "DZ", "account_id": cls.dz.id})]})

    def line(self, amount, ref):
        return self.env["account.bank.statement.line"].create({
            "journal_id": self.journal.id, "date": "2026-02-26", "payment_ref": ref, "amount": amount})

    def by_account(self, line):
        return {l.account_id: l.balance for l in line.move_id.line_ids
                if l.account_id != self.journal.default_account_id}

    def test_tax_payment_is_split_as_its_text_says(self):
        line = self.line(-625.00, "Tax office 2602+41250L+19500DB+1750DZ 202602262043514 - 163954043")
        line._matcher_apply_rule(self.rule)
        self.assertEqual(self.by_account(line), {self.wage_tax: 412.50, self.db: 195.00, self.dz: 17.50})
        self.assertTrue(line.is_reconciled)
        self.assertEqual(line.matcher_state, "done")
        self.assertEqual(str(line.move_id.date), "2026-02-26")
        self.assertAlmostEqual(sum(line.move_id.line_ids.mapped("balance")), 0.0)

    def test_text_with_matching_parts_finds_the_rule_without_keyword(self):
        line = self.line(-625.00, "2602+41250L+19500DB+1750DZ")
        self.assertEqual(line._matcher_find_rule(line._matcher_normalise(line._matcher_text())), self.rule)
        other = self.line(-625.00, "2602+41250L+19500DB+1750XX")
        self.assertFalse(other._matcher_find_rule(other._matcher_normalise(other._matcher_text())))

    def test_doubt_books_the_whole_amount_on_the_rule_account(self):
        wrong_sum = self.line(-1000.00, "Tax office 2602+41250L+19500DB+1750DZ")
        unknown_code = self.line(-512.50, "Tax office 2602+41250L+10000XX")
        plain = self.line(-55.0, "Tax office payroll taxes")
        for line, amount in ((wrong_sum, 1000.0), (unknown_code, 512.50), (plain, 55.0)):
            line._matcher_apply_rule(self.rule)
            self.assertEqual(self.by_account(line), {self.wage_tax: amount})
            self.assertTrue(line.is_reconciled)

    def test_split_refuses_partner_accounts_and_odd_codes(self):
        receivable = self.company_data["default_account_receivable"]
        with self.assertRaises(Exception):
            self.rule.write({"split_ids": [(0, 0, {"code": "K", "account_id": receivable.id})]})
        with self.assertRaises(Exception):
            self.rule.write({"split_ids": [(0, 0, {"code": "1+", "account_id": self.db.id})]})

    def test_voucher_text_is_read_from_the_voucher_page_only(self):
        period, lines = parse_voucher([JOURNAL_PAGE, VOUCHER_PAGE])
        self.assertEqual(str(period), "2026-12-31")
        self.assertEqual(len(lines), 5)
        self.assertIn(("62000", "Gehälter", 1000.0), lines)
        self.assertIn(("35400", "Verr. Lohnsteuer", -150.0), lines)
        self.assertEqual(parse_voucher([JOURNAL_PAGE]), (None, []))
        self.assertEqual(parse_voucher(["Posting voucher\nMarch 2027\n6200 Salaries 10,00\n3640 Net -10,00"]),
                         (period.replace(year=2027, month=3), [("6200", "Salaries", 10.0), ("3640", "Net", -10.0)]))

    def wizard(self):
        return self.env["account.statement.payroll.voucher.wizard"].create({"voucher_file": b"eA=="})

    def test_voucher_becomes_an_entry_on_mapped_accounts(self):
        wizard = self.wizard()
        with self.assertRaises(UserError) as missing:
            wizard._voucher_move_vals([VOUCHER_PAGE])
        self.assertIn("35400 Verr. Lohnsteuer", str(missing.exception))
        for code, account in (("35400", self.wage_tax), ("35410", self.db), ("36400", self.net),
                              ("62000", self.salaries), ("66210", self.charges)):
            self.env["account.statement.payroll.account"].create({"code": code, "account_id": account.id})
        move = self.env["account.move"].create(wizard._voucher_move_vals([VOUCHER_PAGE]))
        self.assertEqual(str(move.date), "2026-12-31")
        self.assertEqual(move.state, "draft")
        balances = {l.account_id: l.balance for l in move.line_ids}
        self.assertEqual(balances, {self.wage_tax: -150.0, self.db: -39.0, self.net: -850.0,
                                    self.salaries: 1000.0, self.charges: 39.0})
        with self.assertRaises(UserError):  # the same month a second time
            wizard._voucher_move_vals([VOUCHER_PAGE])
        move.ref = "Payroll 12/2026"  # booked by a user of another language
        with self.assertRaises(UserError):
            wizard._voucher_move_vals([VOUCHER_PAGE])

    def test_voucher_that_does_not_balance_is_refused(self):
        with self.assertRaises(UserError):
            self.wizard()._voucher_move_vals([VOUCHER_PAGE.replace("39,00\n 1.039", "38,00\n 1.039")])
        with self.assertRaises(UserError):
            self.wizard()._voucher_move_vals([JOURNAL_PAGE])
