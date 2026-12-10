"""Current rank wording while retaining legacy storage identifiers."""


def class_terms(text):
    return text.replace("Priorities", "Classes").replace("Priority", "Class")
