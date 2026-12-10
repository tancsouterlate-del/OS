-- Run once in Roblox Studio's Command Bar while editing place 99135049788585.
-- Adds only the TanOS application scripts; does not publish the place.
assert(game.PlaceId == 99135049788585, "Open place 99135049788585 first")
local serverScripts = game:GetService("ServerScriptService")
local playerScripts = game:GetService("StarterPlayer"):WaitForChild("StarterPlayerScripts")
assert(not serverScripts:FindFirstChild("TanOSApplications"), "TanOS application scripts already exist")
assert(not playerScripts:FindFirstChild("TanOSApplicationsUI"), "TanOS application UI already exists")
local folder = Instance.new("Folder")
folder.Name = "TanOSApplications"
folder.Parent = serverScripts
local module = Instance.new("ModuleScript")
module.Name = "PromotionConfig"
module.Source = [====[-- Install as a ModuleScript named PromotionConfig in ServerScriptService.
return {
    PlaceId = 99135049788585,
    GroupId = 32586058,
    BackendUrl = "https://YOUR-APPLICATION-BACKEND.example",
    Applications = {
        ["Priority D"] = {
            RequiredRank = 1,
            Questions = {
                "What is the Monarch Corporation?",
                "How did you find us?",
                "What are the 3 Priorities you can apply for?",
                "What is the name of the rulebook used by the Monarch Corporation and its importance?",
                "Are you planning on joining any departments?",
            },
        },
        ["Priority C"] = {
            RequiredRank = 3,
            Questions = {
                "What is the Monarch Corporation security force named?",
                "Describe where you are and aren't allowed to go into in TS-Z.",
                "When was the Monarch Corporation founded? [Lore]",
                "What is the Monarch Human Service (Regulations Department)?",
                "What is the Research Institute (Innovation Department) and its importance?",
                "What guns are Monarch Corporation Members allowed to use?",
            },
        },
        ["Priority B"] = {
            RequiredRank = 4,
            Questions = {
                "When someone breaks a law, where do you report it?",
                "During a raid all NCM must evacuate the site being raided or reach an emergency shelter and stay there until the raid is over. Describe how you are required to act on-site.",
                "What is the Class-X Overwatch and its importance?",
                "What department maintains the logistics of the Monarch Corporation?",
            },
        },
    },
}
]====]
module.Parent = folder
local server = Instance.new("Script")
server.Name = "ApplicationServer"
server.Source = [====[-- Install in ServerScriptService. Credentials stay in Roblox's secrets store.
local Players = game:GetService("Players")
local HttpService = game:GetService("HttpService")
local ReplicatedStorage = game:GetService("ReplicatedStorage")
local TextService = game:GetService("TextService")
local Config = require(script.Parent:WaitForChild("PromotionConfig"))

local remote = Instance.new("RemoteFunction")
remote.Name = "TanOSApplications"
remote.Parent = ReplicatedStorage
local busy, lastCall, retry = {}, {}, {}

local function request(method, path, data)
    assert(game.PlaceId == Config.PlaceId, "Applications are not configured for this place")
    assert(string.match(Config.BackendUrl, "^https://"), "Set the HTTPS backend address")
    local response = HttpService:RequestAsync({
        Url = Config.BackendUrl .. path,
        Method = method,
        Headers = {
            ["Content-Type"] = "application/json",
            ["Authorization"] = HttpService:GetSecret("TANOS_APPLICATION_TOKEN"):AddPrefix("Bearer "),
        },
        Body = data and HttpService:JSONEncode(data) or nil,
    })
    local decoded = HttpService:JSONDecode(response.Body)
    return response.Success, decoded, response.StatusCode
end

remote.OnServerInvoke = function(player, action, payload)
    -- Roblox supplies player identity; never accept a client-provided UserId/rank.
    if action ~= "catalog" and action ~= "submit" and action ~= "feedback" then
        return {error = "Unknown action"}
    end
    lastCall[player] = lastCall[player] or {}
    if busy[player] or (lastCall[player][action] and os.clock() - lastCall[player][action] < 2) then
        return {error = "Please wait before trying again."}
    end
    busy[player], lastCall[player][action] = true, os.clock()
    local ok, result = pcall(function()
        if action == "catalog" then
            local rank = player:GetRankInGroup(Config.GroupId)
            local available = {}
            for name, application in pairs(Config.Applications) do
                if rank == application.RequiredRank then
                    available[name] = application.Questions
                end
            end
            return {applications = available}
        elseif action == "submit" then
            assert(type(payload) == "table" and type(payload.application) == "string", "Invalid application")
            local application = Config.Applications[payload.application]
            assert(application and player:GetRankInGroup(Config.GroupId) == application.RequiredRank, "Ineligible rank")
            assert(type(payload.answers) == "table" and #payload.answers == #application.Questions, "Answer every question")
            for _, answer in ipairs(payload.answers) do
                assert(type(answer) == "string" and #answer >= 1 and #answer <= 500, "Answer must contain 1–500 bytes")
            end
            -- Reuse the server-created ID after a network failure. Freeze that payload for retry.
            if not retry[player] then
                retry[player] = {
                    request_id = HttpService:GenerateGUID(false), user_id = player.UserId,
                    place_id = game.PlaceId, application = payload.application, answers = payload.answers,
                }
            end
            local success, response, status = request("POST", "/v1/applications", retry[player])
            if success or status == 400 then retry[player] = nil end
            return success and {message = "Application saved. Check feedback for the result."} or response
        elseif action == "feedback" then
            local success, response = request("GET", "/v1/feedback/" .. player.UserId)
            if not success then return response end
            -- Developer feedback is external user-generated text: filter it for this viewer.
            for _, application in ipairs(response.applications) do
                local filtered = TextService:FilterStringAsync(application.feedback, player.UserId)
                application.feedback = filtered:GetNonChatStringForUserAsync(player.UserId)
            end
            return response
        end
        return {error = "Unknown action"}
    end)
    busy[player] = nil
    return ok and result or {error = "Application service unavailable. Try again or ask staff."}
end

Players.PlayerRemoving:Connect(function(player)
    busy[player], lastCall[player], retry[player] = nil, nil, nil
end)
]====]
server.Parent = folder
local client = Instance.new("LocalScript")
client.Name = "TanOSApplicationsUI"
client.Source = [====[-- Install in StarterPlayer > StarterPlayerScripts. UI only; no credentials here.
local Players = game:GetService("Players")
local remote = game:GetService("ReplicatedStorage"):WaitForChild("TanOSApplications")
local player = Players.LocalPlayer
local gui = Instance.new("ScreenGui")
gui.Name, gui.ResetOnSpawn = "MonarchApplications", false
gui.Parent = player:WaitForChild("PlayerGui")
local frame = Instance.new("ScrollingFrame")
frame.Size, frame.Position = UDim2.fromScale(0.7, 0.8), UDim2.fromScale(0.15, 0.1)
frame.BackgroundColor3 = Color3.fromRGB(28, 30, 35)
frame.AutomaticCanvasSize, frame.CanvasSize = Enum.AutomaticSize.Y, UDim2.new()
frame.Visible, frame.Parent = false, gui
local layout = Instance.new("UIListLayout")
layout.Padding, layout.Parent = UDim.new(0, 10), frame
local toggle = Instance.new("TextButton")
toggle.Text, toggle.Size, toggle.Position = "Applications", UDim2.fromOffset(150, 40), UDim2.fromOffset(15, 15)
toggle.Parent = gui

local function label(text)
    local item = Instance.new("TextLabel")
    item.Text, item.TextWrapped, item.TextColor3 = text, true, Color3.new(1, 1, 1)
    item.BackgroundTransparency, item.Size, item.Parent = 1, UDim2.new(1, -20, 0, 65), frame
    item.AutomaticSize = Enum.AutomaticSize.Y
    return item
end
local function button(text, callback)
    local item = Instance.new("TextButton")
    item.Text, item.Size, item.Parent = text, UDim2.new(1, -20, 0, 40), frame
    item.Activated:Connect(callback)
    return item
end
local function clear()
    for _, item in ipairs(frame:GetChildren()) do
        if item:IsA("GuiObject") then item:Destroy() end
    end
end
local function call(action, payload)
    local ok, response = pcall(function() return remote:InvokeServer(action, payload) end)
    return ok and response or {error = "Cannot reach application service."}
end
local function menu()
    clear()
    label("Monarch Corporation — Promotion Applications")
    button("View my feedback", function()
        clear()
        local response = call("feedback")
        if response.error then label(response.error) end
        for _, application in ipairs(response.applications or {}) do
            label(application.application .. " — " .. application.state .. "\n" .. application.feedback)
        end
        button("Back", menu)
    end)
    local response = call("catalog")
    if response.error then label(response.error) end
    local found = false
    for name, questions in pairs(response.applications or {}) do
        found = true
        button("Apply for " .. name, function()
            clear()
            label(name)
            local fields = {}
            for _, question in ipairs(questions) do
                label(question)
                local field = Instance.new("TextBox")
                field.PlaceholderText, field.Text = "Your answer (maximum 500 characters)", ""
                field.MultiLine, field.TextWrapped, field.ClearTextOnFocus = true, true, false
                field.Size, field.Parent = UDim2.new(1, -20, 0, 95), frame
                table.insert(fields, field)
            end
            local status = label("")
            local sending = false
            button("Submit application", function()
                if sending then return end
                sending = true
                local answers = {}
                for _, field in ipairs(fields) do table.insert(answers, field.Text) end
                local submitted = call("submit", {application = name, answers = answers})
                status.Text = submitted.error or submitted.message or "Application saved."
                sending = false
            end)
            button("Back", menu)
        end)
    end
    if not found then label("Your current rank has no eligible promotion application.") end
end
toggle.Activated:Connect(function()
    frame.Visible = not frame.Visible
    if frame.Visible then menu() end
end)
]====]
client.Parent = playerScripts
print("TanOS application scripts installed. Configure PromotionConfig.BackendUrl before publishing.")
