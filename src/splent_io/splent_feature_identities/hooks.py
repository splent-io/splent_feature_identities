"""Template hooks for splent_feature_identities.

The provider features (orcid, github) put their rows on the edit-profile
page; their disconnect buttons open this modal. It goes in layout.scripts,
not in the profile.edit.identities slot, because that slot sits inside the
profile form and the modal carries a form of its own.
"""

from flask import render_template, request

from splent_framework.hooks.template_hooks import register_template_hook


def disconnect_modal():
    if request.endpoint != "profile.edit_profile":
        return ""
    return render_template("hooks/disconnect_modal.html")


register_template_hook("layout.scripts", disconnect_modal)
