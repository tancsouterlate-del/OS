-- Install in ServerScriptService. Credentials stay in Roblox's secrets store.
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
