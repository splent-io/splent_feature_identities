"""Where this feature puts what it draws."""

from splent_framework.hooks.template_hooks import get_template_hooks
from splent_io.splent_feature_identities.hooks import (
    disconnect_modal,
    login_password_hint,
)


def test_the_password_hint_fills_auths_error_hint_slot():
    """auth renders the slot under a wrong email or password only."""
    assert login_password_hint in get_template_hooks("auth.login.error_hint")


def test_the_disconnect_modal_is_drawn_once_per_page():
    assert disconnect_modal in get_template_hooks("layout.scripts")
