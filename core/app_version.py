"""
Application version — bump this when publishing a new GitHub Release.
Tag releases as v{APP_VERSION} (e.g. v1.0.5).
"""

APP_NAME = "Satpuda Core"
APP_VERSION = "1.0.13"

# The build: a new number for EVERY build, also one that replaces the files of the same tag
# (YYYYMMDDNN). The server refuses writes from a build older than its min_build_pc flag
# (server appBuildGate, owner 19 Nov 2026), and the device list shows which PC is old.
APP_BUILD = 2026120404


def version_label() -> str:
    """"1.0.13 (build 2026120402)"."""
    return f"{APP_VERSION} (build {APP_BUILD})"
