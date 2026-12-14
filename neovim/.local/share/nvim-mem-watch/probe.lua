local out = {}
local function add(s) out[#out+1] = s end
add(string.format("lua_heap_kb=%d", collectgarbage("count")))
-- uv handles
local handles = {}
vim.uv.walk(function(h) local t = h:get_type(); handles[t] = (handles[t] or 0) + 1 end)
add("uv handles: " .. vim.inspect(handles, {newline=" ", indent=""}))
-- autocmds
add("autocmds=" .. #vim.api.nvim_get_autocmds({}))
-- buffers: loaded, lines, extmarks per namespace, undo
local ns_tot = {}
local nloaded, lines_tot = 0, 0
local bufinfo = {}
for _, b in ipairs(vim.api.nvim_list_bufs()) do
  if vim.api.nvim_buf_is_loaded(b) then
    nloaded = nloaded + 1
    local n = vim.api.nvim_buf_line_count(b); lines_tot = lines_tot + n
    local em = 0
    for name, id in pairs(vim.api.nvim_get_namespaces()) do
      local ok, m = pcall(vim.api.nvim_buf_get_extmarks, b, id, 0, -1, {})
      if ok then ns_tot[name] = (ns_tot[name] or 0) + #m; em = em + #m end
    end
    local ok, ut = pcall(vim.fn.undotree, b)
    local useq = ok and ut.seq_last or -1
    bufinfo[#bufinfo+1] = {b=b, n=n, em=em, useq=useq, ft=vim.bo[b].filetype, bt=vim.bo[b].buftype, name=vim.fn.fnamemodify(vim.api.nvim_buf_get_name(b), ":~:.")}
  end
end
add(string.format("bufs loaded=%d lines=%d", nloaded, lines_tot))
table.sort(bufinfo, function(a,b) return a.em > b.em end)
for i=1,math.min(8,#bufinfo) do local x=bufinfo[i]; add(string.format("  buf%d em=%d lines=%d undo=%d %s/%s %s", x.b, x.em, x.n, x.useq, x.ft, x.bt, x.name)) end
table.sort(bufinfo, function(a,b) return a.useq > b.useq end)
for i=1,math.min(4,#bufinfo) do local x=bufinfo[i]; add(string.format("  undo-top buf%d undo=%d %s", x.b, x.useq, x.name)) end
local nsl = {}
for k,v in pairs(ns_tot) do if v > 0 then nsl[#nsl+1] = {k,v} end end
table.sort(nsl, function(a,b) return a[2]>b[2] end)
for i=1,math.min(10,#nsl) do add(string.format("  ns %s=%d", nsl[i][1], nsl[i][2])) end
-- lsp clients
for _, c in ipairs(vim.lsp.get_clients()) do
  local req = 0; for _ in pairs(c.requests or {}) do req = req + 1 end
  local nb = 0; for _ in pairs(c.attached_buffers or {}) do nb = nb + 1 end
  local diag = #vim.diagnostic.get(nil, {namespace = vim.lsp.diagnostic.get_namespace(c.id)})
  add(string.format("lsp %s id=%d pending=%d bufs=%d diags=%d", c.name, c.id, req, nb, diag))
end
add("messages_len=" .. #vim.fn.execute("messages"))
-- package.loaded sizes (rough): count keys in each top-level module table
return table.concat(out, "\n")
