import aiohttp


class RobloxGroups:
    def __init__(self, http, group_id, key):
        self.http, self.group_id, self.key = http, group_id, key

    async def request(self, method, path, **kwargs):
        async with self.http.request(
            method,
            "https://apis.roblox.com/cloud/v2/" + path,
            headers={"x-api-key": self.key},
            **kwargs,
        ) as response:
            if response.status >= 400:
                raise RuntimeError(f"Roblox API returned HTTP {response.status}")
            return await response.json()

    async def roles(self):
        result, token = {}, ""
        while True:
            data = await self.request(
                "GET",
                f"groups/{self.group_id}/roles",
                params={"maxPageSize": 20, "pageToken": token},
            )
            for role in data.get("groupRoles", []):
                result[role["path"]] = role["rank"]
            token = data.get("nextPageToken", "")
            if not token:
                return result

    async def membership(self, user_id):
        roles = await self.roles()
        data = await self.request(
            "GET",
            f"groups/{self.group_id}/memberships",
            params={"filter": f"user == 'users/{user_id}'", "maxPageSize": 100},
        )
        members = [
            m for m in data.get("groupMemberships", []) if m.get("user") == f"users/{user_id}"
        ]
        if len(members) != 1:
            if self.group_id == 32586058:
                raise PermissionError(
                    "Join the Monarch Corporation group to apply: https://www.roblox.com/communities/32586058/Monarch-Corporation#!/about"
                )
            raise PermissionError("You must be a member of the Roblox group")
        member = members[0]
        assigned = member.get("roles") or [member["role"]]
        if any(path not in roles for path in assigned):
            raise RuntimeError("Roblox role catalogue incomplete")
        return member, roles, max(roles[path] for path in assigned)

    async def rank(self, user_id):
        _, _, rank = await self.membership(user_id)
        return rank

    async def public_memberships(self, user_id):
        result, cursor = {}, ""
        while True:
            async with self.http.get(
                f"https://groups.roblox.com/v2/users/{user_id}/groups/roles",
                params={"cursor": cursor},
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"Roblox membership lookup returned HTTP {response.status}")
                data = await response.json()
            for entry in data["data"]:
                roles = entry.get("roles") or [entry["role"]]
                result[entry["group"]["id"]] = max(role["rank"] for role in roles)
            cursor = data.get("nextPageCursor")
            if not cursor:
                return result

    async def profile(self, user_id):
        # Public profile requests deliberately omit the Open Cloud credential.
        async with self.http.get(f"https://users.roblox.com/v1/users/{user_id}") as response:
            if response.status != 200:
                raise RuntimeError(f"Roblox profile returned HTTP {response.status}")
            data = await response.json()
        if data.get("id") != user_id:
            raise RuntimeError("Roblox profile identity did not match")
        result = {
            "username": data["name"],
            "display_name": data["displayName"],
            "created": data["created"][:10],
            "status": "Banned" if data.get("isBanned") else "Active",
        }
        try:
            async with self.http.get(
                "https://thumbnails.roblox.com/v1/users/avatar-headshot",
                params={
                    "userIds": str(user_id),
                    "size": "150x150",
                    "format": "Png",
                    "isCircular": "false",
                },
            ) as response:
                if response.status == 200:
                    thumbnails = (await response.json()).get("data", [])
                    for thumbnail in thumbnails:
                        if (
                            thumbnail.get("targetId") == user_id
                            and thumbnail.get("state") == "Completed"
                        ):
                            result["avatar_url"] = thumbnail["imageUrl"]
        except (aiohttp.ClientError, TimeoutError):
            pass  # A thumbnail outage must not block application review.
        return result

    async def promote(self, user_id, required, target):
        member, roles, highest = await self.membership(user_id)
        if highest not in {required, target}:
            raise PermissionError("Current rank changed; promotion needs manual review")
        targets = [path for path, rank in roles.items() if rank == target]
        if len(targets) != 1:
            raise RuntimeError("Promotion target role is unavailable or ambiguous")
        path = member["path"]
        await self.request("POST", path + ":assignRole", json={"role": targets[0]})
        # Remove only the previous priority role; preserve unrelated department roles.
        for assigned in member.get("roles") or [member["role"]]:
            if roles[assigned] == required:
                await self.request("POST", path + ":unassignRole", json={"role": assigned})
        if await self.rank(user_id) != target:
            raise RuntimeError("Promotion not yet confirmed")


def cloud_session():
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
