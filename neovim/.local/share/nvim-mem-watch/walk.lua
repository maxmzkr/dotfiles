local seen = {}
local count = 0
local function size(root)
  local total, stack = 0, {root}
  while #stack > 0 do
    local o = table.remove(stack)
    local t = type(o)
    if (t == "table" or t == "function" or t == "string" or t == "userdata" or t == "thread") and not seen[o] then
      seen[o] = true; count = count + 1
      if t == "string" then total = total + #o + 24
      elseif t == "userdata" or t == "thread" then total = total + 64
      elseif t == "function" then
        total = total + 40
        local i = 1
        while true do
          local n, v = debug.getupvalue(o, i)
          if not n then break end
          total = total + 16; stack[#stack+1] = v; i = i + 1
        end
      else
        total = total + 56
        local mt = getmetatable(o)
        local weak = type(mt) == "table" and mt.__mode
        for k, v in next, o do
          total = total + 32
          if not weak then stack[#stack+1] = k; stack[#stack+1] = v end
        end
      end
    end
  end
  return total
end
size(vim.api); size(vim.fn); size(vim.uv)
local res = {}
local names = {}
for name in pairs(package.loaded) do names[#names+1] = name end
table.sort(names)
for _, name in ipairs(names) do
  local s = (name == "_G") and 0 or size(package.loaded[name])
  if s > 1e6 then res[#res+1] = {name, s} end
end
local reg = debug.getregistry()
local per = {}
for k, v in pairs(reg) do
  local s = size(v)
  local key = "<reg " .. type(v) .. ">"
  if type(v) == "function" then local i = debug.getinfo(v, "S"); key = "<reg fn " .. (i.source or "?"):gsub("^@", ""):gsub(vim.env.HOME, "~") .. ":" .. i.linedefined .. ">" end
  per[key] = (per[key] or 0) + s
end
for k, v in pairs(per) do if v > 1e6 then res[#res+1] = {k, v} end end
res[#res+1] = {"<_G remainder>", size(_G)}
table.sort(res, function(a, b) return a[2] > b[2] end)
local out = {string.format("objects=%d heap=%dKB", count, collectgarbage("count"))}
for i = 1, math.min(25, #res) do out[#out+1] = string.format("%8.1f MB  %s", res[i][2] / 1e6, res[i][1]) end
seen = nil
return table.concat(out, "\n")
