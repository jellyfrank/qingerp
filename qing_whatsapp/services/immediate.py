"""Whether replies are handled straight away, rather than at the next run of the scheduled actions."""
from odoo.modules import module as odoo_module


def enabled():
    # Test cursors cannot be used once a test request or transaction is over; tests use the scheduled actions.
    return not odoo_module.current_test
