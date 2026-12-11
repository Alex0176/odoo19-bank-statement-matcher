from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestPayJournal(AccountTestInvoicingCommon):
    """A bill that says where its payment is expected (field of biricon_hardware_bridge)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.card = cls.env["account.journal"].create({"name": "Test card", "code": "TCRD", "type": "credit"})
        cls.bank = cls.company_data["default_journal_bank"]

    def setUp(self):
        super().setUp()
        if "hb_pay_journal_id" not in self.env["account.move"]._fields:
            self.skipTest("biricon_hardware_bridge >= 19.0.1.10.0 is not installed")
        self.company_data["company"].hb_journal_card_id = self.card

    def _bill(self, amount, method=None, partner=None):
        move = self.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": (partner or self.partner_a).id, "invoice_date": "2026-01-10",
            "invoice_line_ids": [Command.create({"name": "x", "price_unit": amount, "tax_ids": []})]})
        if method:
            move.hb_pay_method = method
        move.action_post()
        return move

    def _line(self, journal, amount, partner=None):
        line = self.env["account.bank.statement.line"].create({
            "journal_id": journal.id, "date": "2026-01-15", "payment_ref": "purchase", "amount": -amount,
            "partner_id": partner.id if partner else False})
        line.action_matcher_refresh()
        return {c.move_line_id.move_id: (c.score, c.rule) for c in line.matcher_candidate_ids}

    def test_posting_pays_nothing(self):
        bill = self._bill(77.7, "card")
        self.assertEqual((bill.hb_pay_journal_id, bill.payment_state), (self.card, "not_paid"))

    def test_the_expected_journal_decides_between_equal_amounts(self):
        by_card, by_cash = self._bill(88.8, "card"), self._bill(88.8, "bank", self.partner_b)
        by_cash.hb_pay_journal_id = self.company_data["default_journal_cash"]
        found = self._line(self.card, 88.8)
        self.assertEqual(found[by_card], (70, "pay_journal"))
        self.assertNotIn(by_cash, found)

    def test_partner_amount_and_journal_beat_partner_and_amount(self):
        plain, by_card = self._bill(99.9), self._bill(99.9, "card")
        found = self._line(self.card, 99.9, self.partner_a)
        self.assertEqual((found[by_card][0], found[plain][0]), (85, 80))

    def test_other_journal_is_not_guessed_on_the_amount(self):
        self._bill(55.5, "card")
        self.assertFalse(self._line(self.bank, 55.5))
