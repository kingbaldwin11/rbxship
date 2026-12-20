-- rbxship e2e harness ------------------------------------------------------------------------
-- `rbxship e2e` puts every module of the game in front of this file as SRC[name] = function(script,
-- game, require), plus RBXSHIP = { server = {...}, remotes = {...} }, and runs the lot inside a
-- server of the saved place through Open Cloud. Client and server share this one VM: the harness
-- fakes the local player, input, the remotes (joined back to back with a little lag) and the
-- DataStore, so the game's own code runs unchanged against the real engine.
--
-- Fill in the test section at the bottom. It must print "E2E PASS" or "E2E FAIL: ..." last.
-- This prelude assumes the usual Rojo layout: src/shared -> ReplicatedStorage.Shared, client and
-- server scripts as init.client / init.server. Change the names in fakeGame/RS if yours differ.
local realRun = game:GetService("RunService")
local realRS = game:GetService("ReplicatedStorage")
local realPlayers = game:GetService("Players")
local real = game
local errors, seen = 0, {}
local function bad(where, e) errors += 1; if not seen[e] then seen[e] = true; print("ERROR", where, e) end end
local function trace(m) return tostring(m) .. "\n" .. debug.traceback() end
local function signal()
	local s = { f = {} }
	function s:Connect(f)
		table.insert(self.f, f)
		return { Disconnect = function() local i = table.find(self.f, f); if i then table.remove(self.f, i) end end, Connected = true }
	end
	function s:Once(f) local c; c = self:Connect(function(...) c.Disconnect(); f(...) end); return c end
	function s:Fire(...)
		for _, f in table.clone(self.f) do
			local a = table.pack(...)
			task.spawn(function() local ok, e = xpcall(function() f(table.unpack(a, 1, a.n)) end, trace); if not ok then bad("signal", e) end end)
		end
	end
	function s:Wait() local got, v = false, nil; local c = self:Connect(function(...) got = true; v = table.pack(...) end); while not got do task.wait() end; c.Disconnect(); return table.unpack(v, 1, v.n) end
	return s
end
if not workspace.CurrentCamera then local c = Instance.new("Camera"); c.Parent = workspace; workspace.CurrentCamera = c end

-- the pretend player ----------------------------------------------------------------------------
local gui = Instance.new("Folder"); gui.Name = "PlayerGui"; gui.Parent = realRS
local store = Instance.new("Folder"); store.Name = "me"; store.Parent = realRS
local me = { UserId = 77, DisplayName = "Tester", Name = "Tester", Parent = true, CharacterAdded = signal(), CharacterRemoving = signal() }
function me:GetAttribute(k) return store:GetAttribute(k) end
function me:SetAttribute(k, v) store:SetAttribute(k, v) end
function me:WaitForChild(n) if n == "PlayerGui" then return gui end return store:WaitForChild(n) end
function me:FindFirstChild(n) if n == "PlayerGui" then return gui end return store:FindFirstChild(n) end
function me:GetJoinData() return {} end
function me:Kick(msg) print("KICK", msg) end
local SPAWN = CFrame.new(0, 20, 0)
local desc = Instance.new("HumanoidDescription")
function me:LoadCharacter()
	if me.Character then me.CharacterRemoving:Fire(me.Character); me.Character:Destroy() end
	local m = realPlayers:CreateHumanoidModelFromDescription(desc, Enum.HumanoidRigType.R15)
	m.Name = "Tester"
	m:PivotTo(SPAWN)
	m.Parent = workspace
	me.Character = m
	me.CharacterAdded:Fire(m)
end
local Players = { LocalPlayer = me, PlayerAdded = signal(), PlayerRemoving = signal(), CharacterAutoLoads = true }
function Players:GetPlayers() return { me } end
function Players:GetPlayerFromCharacter(m) return if m == me.Character then me else nil end
function Players:GetPlayerByUserId(i) return if i == me.UserId then me else nil end
function Players:CreateHumanoidModelFromDescription(d, t) return realPlayers:CreateHumanoidModelFromDescription(d, t) end

-- input -----------------------------------------------------------------------------------------
local keys, buttons, mouseDelta = {}, {}, Vector2.zero
local UIS = { InputBegan = signal(), InputEnded = signal(), InputChanged = signal(), MouseBehavior = Enum.MouseBehavior.Default, MouseIconEnabled = true }
function UIS:IsKeyDown(k) return keys[k] == true end
function UIS:IsMouseButtonPressed(b) return buttons[b] == true end
function UIS:GetMouseDelta() local d = mouseDelta; mouseDelta = Vector2.zero; return d end
function UIS:GetMouseLocation() return Vector2.new(960, 540) end
function UIS:GetFocusedTextBox() return nil end
local K = Enum.KeyCode
local function press(k) keys[k] = true; UIS.InputBegan:Fire({ KeyCode = k, UserInputType = Enum.UserInputType.Keyboard }, false) end
local function release(k) keys[k] = nil; UIS.InputEnded:Fire({ KeyCode = k, UserInputType = Enum.UserInputType.Keyboard }, false) end
local function tap(k) press(k); task.wait(.05); release(k) end
local function hold(k, seconds) press(k); task.wait(seconds); release(k) end
local function button(b, on)
	buttons[b] = on or nil
	;(on and UIS.InputBegan or UIS.InputEnded):Fire({ KeyCode = K.Unknown, UserInputType = b }, false)
end
local function look(dx, dy)
	mouseDelta += Vector2.new(dx, dy)
	UIS.InputChanged:Fire({ KeyCode = K.Unknown, UserInputType = Enum.UserInputType.MouseMovement, Delta = Vector3.new(dx, dy, 0) }, false)
end

-- remotes, joined back to back with a little lag --------------------------------------------------
local Net = {}
local count = {}
for _, spec in RBXSHIP.remotes do
	local n = spec.name
	local r = { Name = n, OnServerEvent = signal(), OnClientEvent = signal() }
	function r:FireServer(...) count[n] = (count[n] or 0) + 1; local a = table.pack(...); task.delay(.04, function() self.OnServerEvent:Fire(me, table.unpack(a, 1, a.n)) end) end
	function r:FireClient(p, ...)
		if p ~= me then return end
		count[n] = (count[n] or 0) + 1
		local a = table.pack(...)
		task.delay(.04, function() self.OnClientEvent:Fire(table.unpack(a, 1, a.n)) end)
	end
	function r:FireAllClients(...) self:FireClient(me, ...) end
	function r:InvokeServer(...) task.wait(.06); return r.OnServerInvoke(me, ...) end
	function r:InvokeClient(p, ...) task.wait(.06); return r.OnClientInvoke(...) end
	Net[n] = r
end

-- frames: the client's RenderStepped runs off the server's Heartbeat -------------------------------
local bound = {}
local Render = signal()
local Run = { Heartbeat = realRun.Heartbeat, RenderStepped = Render, Stepped = realRun.Stepped, PreSimulation = realRun.Stepped, PostSimulation = realRun.Heartbeat }
function Run:IsServer() return false end
function Run:IsClient() return true end
function Run:IsStudio() return true end
function Run:BindToRenderStep(n, _, f) bound[n] = f end
function Run:UnbindFromRenderStep(n) bound[n] = nil end
local frames, worst, spent = 0, 0, 0
realRun.Heartbeat:Connect(function(dt)
	local t = os.clock()
	for _, f in table.clone(Render.f) do local ok, e = xpcall(f, trace, dt); if not ok then bad("render", e) end end
	for n, f in table.clone(bound) do local ok, e = xpcall(f, trace, dt); if not ok then bad(n, e) end end
	local d = os.clock() - t
	frames += 1; spent += d; worst = math.max(worst, d)
end)
local ServerRun = { Heartbeat = realRun.Heartbeat, Stepped = realRun.Stepped, PreSimulation = realRun.Stepped, PostSimulation = realRun.Heartbeat }
function ServerRun:IsServer() return true end
function ServerRun:IsClient() return false end
function ServerRun:IsStudio() return true end

-- an in-memory DataStore, so a test never touches real saves ---------------------------------------
local shelf = {}
local Store = { GetDataStore = function(_, name) return {
	GetAsync = function(_, k) return shelf[name .. k] end, SetAsync = function(_, k, v) shelf[name .. k] = v end,
	UpdateAsync = function(_, k, f) local v = f(shelf[name .. k]); if v ~= nil then shelf[name .. k] = v end; return shelf[name .. k] end,
	RemoveAsync = function(_, k) shelf[name .. k] = nil end } end }
local StarterGui = { SetCoreGuiEnabled = function() end, SetCore = function() end }

-- require: every module comes from SRC, loaded once, with the game its side sees -------------------
local function names()
	return setmetatable({
		WaitForChild = function(self, n) return self[n] end,
		FindFirstChild = function(_, n) if SRC[n] then return { mod = n } end return nil end,
	}, { __index = function(_, n) return { mod = n } end })
end
local RS = setmetatable({
	Shared = names(),
	WaitForChild = function(_, n) if n == "Shared" then return names() elseif n == "Net" then return Net end return realRS:WaitForChild(n, 10) end,
	FindFirstChild = function(_, n) if n == "Shared" then return names() elseif n == "Net" then return Net end return realRS:FindFirstChild(n) end,
}, { __index = function(_, n) if n == "Net" then return Net end return realRS[n] end })
local function fakeGame(server)
	return setmetatable({}, { __index = function(_, k)
		if k == "GetService" then
			return function(_, n)
				return ({ Players = Players, DataStoreService = Store, UserInputService = UIS, RunService = server and ServerRun or Run,
					StarterGui = StarterGui, ReplicatedStorage = RS } :: any)[n] or real:GetService(n)
			end
		end
		if k == "PrivateServerId" then return "" end
		if k == "PrivateServerOwnerId" then return 0 end
		local v = real[k]
		if type(v) == "function" then return function(_, ...) return v(real, ...) end end
		return v
	end })
end
local games = { S = fakeGame(true), C = fakeGame(false) }
local SERVER = table.clone(RBXSHIP.server); SERVER.ServerMain = true
local loaded = { Net = Net }
local function load(tok)
	local n = if type(tok) == "string" then tok else tok.mod
	if loaded[n] == nil then
		assert(SRC[n], "no module " .. tostring(n))
		local script = setmetatable({ Parent = names(), Name = n }, { __index = names() })
		loaded[n] = SRC[n](script, games[SERVER[n] and "S" or "C"], load) or true
	end
	return loaded[n]
end
local function main(n) local ok, e = xpcall(function() load({ mod = n }) end, trace); print(n, ok, ok and "" or e); if not ok then errors += 1 end end
local function say(...) print(string.format("[%6.1f]", os.clock() % 10000), ...) end
local function check(what, ok, ...) if ok then say("ok  ", what, ...) else errors += 1; say("FAIL", what, ...) end end
local function waitFor(f, limit) local t = 0; while not f() and t < limit do task.wait(.25); t += .25 end; return f() end

-- the test ----------------------------------------------------------------------------------------
main("ServerMain")
task.spawn(main, "ClientMain")
task.wait(1)
if Players.CharacterAutoLoads and not me.Character then me:LoadCharacter() end
check("a character spawned", waitFor(function() return me.Character ~= nil end, 10))
-- Drive the game like a player and check what should happen, for example:
--   hold(K.W, 1.5)
--   check("walked forward", (me.Character:GetPivot().Position - SPAWN.Position).Magnitude > 5)
--   tap(K.E); task.wait(.5)
--   check("menu opened", loaded.Menu.visible)

say("client frames", frames, ("avg %.1f ms, worst %.1f ms"):format(spent / math.max(frames, 1) * 1000, worst * 1000))
say("remote counts", game:GetService("HttpService"):JSONEncode(count))
print(errors == 0 and "E2E PASS" or ("E2E FAIL: " .. errors .. " errors"))
