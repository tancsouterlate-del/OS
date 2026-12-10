-- Install as a ModuleScript named PromotionConfig in ServerScriptService.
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
