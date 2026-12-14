local function find_preview_script()
  local home = (os and os.getenv and os.getenv("HOME")) or ""
  if home == "" then return nil end
  local candidates = {
    home .. "/.gemini/config/plugins/rex-agy-mdp/scripts/preview_reply.py",
    home .. "/Code/rex-agy-mdp/scripts/preview_reply.py",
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
  name = "agy_markdown_preview",
  title = "Antigravity: Open Message in Markdown Preview",
  args = { n = "string?" },
  run = function(ctx, args)
    local script = find_preview_script()
    if not script then
      error("rex-agy-mdp script not found. Install the plugin or clone rex-agy-mdp.", 0)
    end
    local n = (args and args.n ~= nil) and tostring(args.n) or ""
    if n == "" and ctx and ctx.origin == "palette" then
      local val = rex.ui.input{
        title = "Antigravity: Open Message in Markdown Preview",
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
    local cmd = { "/usr/bin/python3", script }
    if block_id ~= "" then
      table.insert(cmd, "--block")
      table.insert(cmd, block_id)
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

rex.bind("cmd+shift+m", "agy_markdown_preview")
