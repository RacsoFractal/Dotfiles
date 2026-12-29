local vars = require("variables")

hl.on("hyprland.start", function()
    hl.exec_cmd("hyprctl setcursor Korkhon-blue 24")

    -- Desktop shell
    hl.exec_cmd("hyprpaper")
    hl.exec_cmd("hypridle")
    hl.exec_cmd("~/.config/sh-scripts/waybar-launch.sh")

    hl.exec_cmd("~/.config/sh-scripts/calendar-daemon.py")
    hl.exec_cmd("eww daemon")
    hl.exec_cmd("eww open left-bar")

    -- Clipboard history
    hl.exec_cmd("cliphist wipe")
    hl.exec_cmd("cliphist store")
    hl.exec_cmd("/home/racso/.config/sh-scripts/cliphist-notify.sh")
    hl.exec_cmd("wl-paste --watch cliphist store")
    hl.exec_cmd("wl-paste --watch --primary cliphist store")

    -- Apps pinned to their workspaces
    hl.exec_cmd(vars.terminal,   { workspace = 1 })
    hl.exec_cmd(vars.webBrowser, { workspace = 8 })
    -- Both apps share one Chromium profile/singleton: launching them back to
    -- back raced at login and the loser exited silently. Serialize via the
    -- launcher, which waits for real readiness and logs every step.
    hl.exec_cmd("~/.config/sh-scripts/chromium-apps-launch.sh")

    hl.exec_cmd("fcitx5 -d --disable=notificationitem")

    -- Input language toggling
    hl.exec_cmd("~/.config/sh-scripts/input-lang-watch.sh")
end)
