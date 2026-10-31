"""identities feature configuration.

[tool.splent.config_schema] in pyproject.toml declares every key this
feature reads, and the framework resolves each one into app.config, typed,
right after inject_config: the default, the product's [tool.splent.config],
then the environment. A value of the wrong type (a timeout of "soon", a
base that is not an http(s) address) stops the start, naming the key.
"""


def inject_config(app):
    """Nothing to derive: the framework resolves every declared key."""
