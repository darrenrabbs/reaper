#!/bin/bash
# <xbar.title>Mac Reaper</xbar.title>
# <xbar.desc>Disk and memory watchdog: what was cleared, what could be, and approvals.</xbar.desc>
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
#
# SwiftBar plugin. Draws the menu with the Python version when Homebrew's Python 3.12+
# and ~/.mac-reaper/mac-reaper.pyz are there, and with the bash version otherwise.
PY=/opt/homebrew/bin/python3
APP="$HOME/.mac-reaper/mac-reaper.pyz"
if [ -x "$PY" ] && [ -f "$APP" ] && "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
  exec "$PY" "$APP" --menu
fi
exec /bin/bash "$HOME/.mac-reaper/mac-reaper.sh" --menu
