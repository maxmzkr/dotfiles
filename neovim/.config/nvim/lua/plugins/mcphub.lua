-- mcphub.nvim v7 (2026-12-17) needs mcp-hub >= 5.1.0 from npm, released the same day.
-- Where npm can't serve that yet (registries that hold back new releases), stay on
-- v6.2.0, which pairs with mcp-hub 4.2.x. A once-a-day background `npm view` notices
-- when 5.1.0+ becomes installable; the next start then unpins and updates to v7, so
-- nobody has to remember. Per-machine state lives in stdpath("state"):
--   mcphub-v7          absent = pinned, "pending" = update on next start, "done" = on v7
--   mcphub-v7.checked  mtime = last npm check
local flag = vim.fn.stdpath("state") .. "/mcphub-v7"

local function read(path)
	local f = io.open(path)
	if not f then
		return nil
	end
	local s = f:read("*l")
	f:close()
	return s
end

local function write(path, s)
	local f = io.open(path, "w")
	if f then
		f:write(s, "\n")
		f:close()
	end
end

local state = read(flag)

return {
	{
		"ravitemer/mcphub.nvim",
		tag = state == nil and "v6.2.0" or nil,
		dependencies = { "nvim-lua/plenary.nvim" },
		build = "bundled_build.lua",
		lazy = false,
		cmd = "MCPHub",
		keys = {
			{ "<leader>am", "<cmd>MCPHub<cr>", desc = "MCP Hub" },
		},
		init = function()
			if state == "pending" then
				-- Unpinned this start: move the checkout to v7, whose build installs mcp-hub 5.x.
				vim.api.nvim_create_autocmd("User", {
					pattern = "VeryLazy",
					once = true,
					callback = function()
						write(flag, "done")
						vim.notify("mcphub.nvim: mcp-hub 5.x is installable now, updating to v7")
						require("lazy").update({ plugins = { "mcphub.nvim" }, show = false })
					end,
				})
			elseif state == nil then
				local stamp = flag .. ".checked"
				local st = vim.uv.fs_stat(stamp)
				if st and os.time() - st.mtime.sec < 86400 then
					return
				end
				vim.defer_fn(function()
					write(stamp, tostring(os.time()))
					-- Exit 0 with a version once a match exists; E404 "No match found" until then.
					vim.system({ "npm", "view", "mcp-hub@>=5.1.0", "version" }, { text = true }, function(r)
						if r.code == 0 and (r.stdout or ""):match("5%.%d+%.%d+") then
							write(flag, "pending")
							vim.schedule(function()
								vim.notify("mcphub.nvim: mcp-hub 5.x is installable now; v7 installs on the next start")
							end)
						end
					end)
				end, 5000)
			end
		end,
		opts = {
			use_bundled_binary = true,
			auto_approve = false,
			workspace = {
				look_for = { ".mcphub/servers.json" },
			},
			extensions = {
				codecompanion = {
					show_result_in_chat = true,
					make_vars = true,
					make_slash_commands = true,
				},
			},
		},
	},
}
