"""Read-only check: authentication, headers, group, starting balances. No writes."""
import asyncio
import aiohttp
from quota.sheets import Sheets
from quota.roblox import roster

async def main():
    sheet = Sheets()
    sheet.connect()
    layouts = sheet.read()
    async with aiohttp.ClientSession() as session:
        people = await roster(session)
    balances = Sheets.baseline(layouts, people)
    for title, layout in layouts.items():
        print(f'{title}: headers OK, {len(layout["entries"])} named rows')
    print(f'Roblox group: {len(people)} members; {len(balances)} starting balances matched')
    print('Read-only check passed. No cells or database records changed.')

if __name__ == '__main__':
    asyncio.run(main())
