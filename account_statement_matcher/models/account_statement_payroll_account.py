# Copyright 2026 Biricon IT Services GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl-3.0).
"""Accounts of the payroll office, mapped to the accounts of this company.

A payroll office posts on its own chart: 62000 for salaries, 35400 for wage
tax owed. The company's chart knows the same things under other numbers. One
line here per account of the voucher that has no account of the same number.
"""

from odoo import fields, models


class AccountStatementPayrollAccount(models.Model):
    _name = "account.statement.payroll.account"
    _description = "Payroll Voucher Account"
    _order = "code, id"
    _rec_name = "code"

    company_id = fields.Many2one(
        comodel_name="res.company", required=True, default=lambda self: self.env.company)
    code = fields.Char(string="Account on the voucher", required=True)
    name = fields.Char(string="Name on the voucher")
    account_id = fields.Many2one(
        comodel_name="account.account", string="Book on account", required=True)

    _code_company_uniq = models.Constraint(
        "unique(company_id, code)",
        "An account of the voucher is mapped once per company.",
    )
