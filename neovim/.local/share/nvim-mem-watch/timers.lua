local g = {}
vim.uv.walk(function(h)
  if h:get_type() == "timer" then
    local k = string.format("active=%s repeat=%d", tostring(h:is_active()), h:get_repeat())
    g[k] = (g[k] or 0) + 1
  end
end)
local out = {}
for k, v in pairs(g) do out[#out+1] = v .. "  " .. k end
table.sort(out, function(a,b) return tonumber(a:match("^%d+")) > tonumber(b:match("^%d+")) end)
return string.format("heap_kb=%d\n", collectgarbage("count")) .. table.concat(out, "\n")
