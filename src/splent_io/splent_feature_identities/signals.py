"""Signals for splent_feature_identities.

identity-linked is sent after a signed-in user links a provider account
through the connect flow, with ``user``, ``provider`` and ``provider_id``.
An account opened through a provider is announced by auth's user-registered
instead (with ``provider``), not by this one.

identity-disconnected is sent after a user unlinks a provider account, with
``user``, ``provider`` and ``provider_id``, for a feature that keeps
something about the link to forget it. The provider features keep nothing
of their own: what they show is read from external_identity, so the
disconnect alone is enough for them.

The owner is mailed a notice of both, by this feature, so a listener need
not.
"""

from splent_framework.signals.signal_utils import define_signal

identity_linked = define_signal("identity-linked", "splent_feature_identities")
identity_disconnected = define_signal(
    "identity-disconnected", "splent_feature_identities"
)
