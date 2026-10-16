"""Signals for splent_feature_identities.

identity-disconnected is sent after a user unlinks a provider account, so
the provider feature can drop what it keeps of its own (the ORCID iD on the
profile, the GitHub login), or a later sign-in would still resolve the
account through it.
"""

from splent_framework.signals.signal_utils import define_signal

identity_disconnected = define_signal(
    "identity-disconnected", "splent_feature_identities"
)
