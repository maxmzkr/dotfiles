local reg = debug.getregistry()
local g = {}
for k, v in pairs(reg) do
  if type(v) == "function" then
    local i = debug.getinfo(v, "S")
    local key = (i.source or "?"):gsub("^@", ""):gsub(vim.env.HOME, "~") .. ":" .. (i.linedefined or 0)
    g[key] = (g[key] or 0) + 1
  end
end
local out = {}
for k, v in pairs(g) do if v >= 3 then out[#out+1] = {k, v} end end
table.sort(out, function(a,b) return a[2] > b[2] end)
local s = {}
for i=1,math.min(20,#out) do s[#s+1] = out[i][2] .. "  " .. out[i][1] end
return table.concat(s, "\n")
