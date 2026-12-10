"""One-time import of user-provided public logo assets."""

from pathlib import Path
from urllib.request import Request, urlopen

SOURCES = {
    "monarch.png": "https://cdn.discordapp.com/attachments/1503851691567484938/1558193206225543280/Monarch_Corporation.png?ex=6acb34c2&is=6ac9e342&hm=838e0fca5eb2d6382210c51ba95d59c160b01e0c7504e8afaa01b3342644e446",
    "security.png": "https://cdn.discordapp.com/attachments/1503851691567484938/1558193445573623838/SC.png?ex=6acb34fb&is=6ac9e37b&hm=df5a0115527153d83d92dd48d254763b4ec77c17e6f819d7b9098403a64b5d3b",
    "research.png": "https://cdn.discordapp.com/attachments/1503851691567484938/1558193600662077591/ID.png?ex=6acb3520&is=6ac9e3a0&hm=0c1c2f3d62c321d7517ea4b2160996d8042bd64a777cd6cd6cf34b17faf71fd1",
    "logistics.png": "https://cdn.discordapp.com/attachments/1503851691567484938/1558193681264025702/ED.png?ex=6acb3533&is=6ac9e3b3&hm=d32a7524dd22d69e8c4f7506f59f1120f43bd0bbee86177875dc16b36fe52624",
    "intelligence.png": "https://cdn.discordapp.com/attachments/1503851691567484938/1558194122819637409/IOB.png?ex=6acb359c&is=6ac9e41c&hm=3a484e7efc3faa3dbb09429f0a6bc1fd71478855bda22dcdc4cbf2de6e0986cf",
    "directive.png": "https://cdn.discordapp.com/attachments/1503851691567484938/1503922126866874488/23d3da89f29ebe1d79ec844de75bc743.png?ex=6acb85e0&is=6aca3460&hm=25646ca06c1977de26b7861c6c9f2714f0c7eb8b415ed7c471dab9b0d062fb64",
}


def main():
    destination = Path(__file__).resolve().parent / "assets" / "logos"
    destination.mkdir(parents=True, exist_ok=True)
    for filename, url in SOURCES.items():
        with urlopen(
            Request(url, headers={"User-Agent": "TanOS-logo-import"}), timeout=30
        ) as response:
            content = response.read(8_000_001)
        if not content.startswith(b"\x89PNG\r\n\x1a\n") or len(content) > 8_000_000:
            raise ValueError(f"Invalid PNG: {filename}")
        (destination / filename).write_bytes(content)
        print(f"Saved {filename}")


if __name__ == "__main__":
    main()
