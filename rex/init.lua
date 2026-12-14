local function find_open_message_script()
  local home = (os and os.getenv and os.getenv("HOME")) or ""
  if home == "" then return nil end
  local candidates = {
    home .. "/.gemini/config/plugins/rex-agy-open-message/scripts/open_message.py",
    home .. "/Code/rex-agy-open-message/scripts/open_message.py",
  }
  for _, path in ipairs(candidates) do
    local f = io and io.open and io.open(path, "r")
    if f then
      f:close()
      return path
    end
  end
  return nil
end

rex.action{
  name = "agy_open_message",
  title = "Antigravity: Open Message",
  args = { n = "string?", app = "string?" },
  run = function(ctx, args)
    local script = find_open_message_script()
    if not script then
      error("rex-agy-open-message script not found. Install the plugin or clone rex-agy-open-message.", 0)
    end
    local n = (args and args.n ~= nil) and tostring(args.n) or ""
    if n == "" and ctx and ctx.origin == "palette" then
      local val = rex.ui.input{
        title = "Antigravity: Open Message",
        placeholder = "Response index n (leave empty for 1)",
        value = "",
        confirm = "Open",
      }
      if val == nil then
        return
      end
      n = val
    end
    local block_id = (ctx and ctx.block_id) or ""
    local app = (args and args.app ~= nil) and tostring(args.app) or ""
    local cmd = { "/usr/bin/python3", script }
    if block_id ~= "" then
      table.insert(cmd, "--block")
      table.insert(cmd, block_id)
    end
    if app ~= "" then
      table.insert(cmd, "--app")
      table.insert(cmd, app)
    end
    if n ~= "" then
      table.insert(cmd, n)
    end
    local r, err = rex.exec(cmd, { timeout = 5 })
    if r == nil then
      error(err, 0)
    end
    if not r.ok then
      local msg = (r.stdout ~= nil and r.stdout ~= "") and r.stdout or (r.stderr or "failed")
      error(msg:gsub("%s+$", ""), 0)
    end
    local out = (r.stdout or ""):gsub("%s+$", "")
    return { message = out }
  end,
}

rex.bind("cmd+shift+m", "agy_open_message")
