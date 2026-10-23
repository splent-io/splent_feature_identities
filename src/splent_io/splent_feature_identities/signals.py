"""Signals for splent_feature_identities.

identity-disconnected is sent after a user unlinks a provider account, with
``user``, ``provider`` and ``provider_id``, for a feature that keeps
something about the link to forget it. The provider features keep nothing
of their own: what they show is read from external_identity, so the
disconnect alone is enough for them.
"""

from splent_framework.signals.signal_utils import define_signal

identity_disconnected = define_signal(
    "identity-disconnected", "splent_feature_identities"
)
