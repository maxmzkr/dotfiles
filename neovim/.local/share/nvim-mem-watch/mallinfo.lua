local ffi = require("ffi")
pcall(ffi.cdef, [[
struct dbg_mallinfo2 { size_t arena, ordblks, smblks, hblks, hblkhd, usmblks, fsmblks, uordblks, fordblks, keepcost; };
struct dbg_mallinfo2 mallinfo2(void);
]])
local m = ffi.C.mallinfo2()
local MB = function(x) return string.format("%.0fMB", tonumber(x) / 1048576) end
return string.format("arena(brk)=%s mmapped=%s(%d chunks) in_use=%s free_in_arena=%s free_chunks=%d top_releasable=%s lua_heap=%dMB",
  MB(m.arena), MB(m.hblkhd), tonumber(m.hblks), MB(m.uordblks), MB(m.fordblks), tonumber(m.ordblks), MB(m.keepcost), collectgarbage("count") / 1024)
