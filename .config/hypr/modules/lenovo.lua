local vars = require("variables")

-- Personal Lenovo monitor. Everything (exact description and workspace range)
-- comes from the manifest; no approval/permit/lease state exists here. Any
-- external display whose description does not match keeps the generic mirror
-- rule from monitors.lua.
local manifestPath = (os.getenv("HOME") or "/home/racso") .. "/.config/hypr/monitors/lenovo.conf"
local firstWorkspace, lastWorkspace = 11, 20

local function readManifest()
    local file = io.open(manifestPath, "r")
    if not file then
        return nil
    end
    local values = {}
    for line in file:lines() do
        local key, value = line:match("^%s*([%w_]+)%s*=%s*(.-)%s*$")
        if key then
            values[key] = value
        end
    end
    file:close()
    local description = values.description
    local first = tonumber(values.workspace_first)
    local last = tonumber(values.workspace_last)
    if type(description) ~= "string" or description == ""
        or not first or not last or first > last then
        return nil
    end
    return { description = description, first = first, last = last }
end

local manifest = readManifest()
if not manifest then
    io.stderr:write("lenovo: manifest missing or invalid; personal features disabled\n")
    return {}
end

local selector = "desc:" .. manifest.description
firstWorkspace, lastWorkspace = manifest.first, manifest.last

local function lenovoMonitor()
    for _, monitor in ipairs(hl.get_monitors()) do
        if monitor.description == manifest.description then
            return monitor
        end
    end
    return nil
end

-- Extend the personal monitor only when its exact description matches.
hl.monitor({
    output   = selector,
    mode     = "preferred",
    position = "auto-right",
    scale    = "auto",
})

local rulesApplied = false
local function applyWorkspaceRules()
    if rulesApplied then
        return
    end
    for id = firstWorkspace, lastWorkspace do
        hl.workspace_rule({
            workspace  = tostring(id),
            monitor    = selector,
            persistent = true,
        })
    end
    rulesApplied = true
end

-- Make 11..20 actually exist on the personal monitor. Focusing a workspace
-- that carries a monitor rule creates it there; the previously focused
-- workspace is focused back afterwards so nothing else changes.
local function materializeWorkspaces()
    local monitor = lenovoMonitor()
    if not monitor then
        return
    end
    local previous = hl.get_active_workspace()
    local previousName = previous and previous.name or nil
    hl.dispatch(hl.dsp.focus({ monitor = monitor.name }))
    for id = firstWorkspace, lastWorkspace do
        local workspace = hl.get_workspace(tostring(id))
        if not workspace then
            hl.dispatch(hl.dsp.focus({ workspace = tostring(id) }))
            workspace = hl.get_workspace(tostring(id))
        end
        if workspace and workspace.windows == 0
            and workspace.monitor and workspace.monitor.name ~= monitor.name then
            hl.dispatch(hl.dsp.workspace.move({
                workspace = tostring(id),
                monitor   = selector,
            }))
        end
    end
    if previousName then
        hl.dispatch(hl.dsp.focus({ workspace = previousName }))
    end
end

local function reconcile()
    if lenovoMonitor() then
        applyWorkspaceRules()
        materializeWorkspaces()
    end
end

hl.on("monitor.added", function(monitor)
    if monitor and monitor.description == manifest.description then
        reconcile()
    end
end)

hl.on("config.reloaded", function()
    reconcile()
end)

hl.on("hyprland.start", function()
    reconcile()
end)

-- SUPER+CTRL+1..0 focuses workspaces 11..20 (0 = 20); SUPER+CTRL+SHIFT+1..0
-- moves the selected window there without following it. Both do nothing while
-- the exact Lenovo monitor is absent.
for offset = 0, 9 do
    local id = firstWorkspace + offset
    local key = tostring((offset + 1) % 10)
    hl.bind(vars.mainMod .. " + CTRL + " .. key, function()
        if not lenovoMonitor() then
            return
        end
        hl.dispatch(hl.dsp.focus({ workspace = tostring(id) }))
    end, { description = "Focus Lenovo workspace " .. id })
    hl.bind(vars.mainMod .. " + CTRL + SHIFT + " .. key, function()
        if not lenovoMonitor() then
            return
        end
        local window = hl.get_active_window()
        if not window or not window.address then
            return
        end
        hl.dispatch(hl.dsp.window.move({
            workspace = tostring(id),
            window    = "address:" .. window.address,
            follow    = false,
        }))
    end, { description = "Move window to Lenovo workspace " .. id })
end

return {}
