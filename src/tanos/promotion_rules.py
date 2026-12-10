"""Trusted promotion configuration and application input validation."""

import json
from pathlib import Path

from tanos.class_terms import class_terms


def application_name(name):
    return {
        "SC": "Security Corps",
        "RI": "Research Institute",
        "LES": "Logistics and Engineering Services",
    }.get(name, class_terms(name))


def load_promotions():
    config = json.loads(Path("config/promotions.json").read_text(encoding="utf-8"))
    for name, department in config.get("department_applications", {}).items():
        if department.get("enabled"):
            config["applications"][name] = dict(department, department=True)
    for application in config["applications"].values():
        if (
            not application.get("department")
            and application["target_rank"] <= application["required_rank"]
        ):
            raise ValueError("Promotion target must be higher than starting rank")
        if not application["questions"]:
            raise ValueError("Application questions are required")
    return config


def validate_application(config, name, current_rank, answers):
    if current_rank == 2:
        raise PermissionError("Class E members cannot apply.")
    application = config["applications"].get(name)
    if application is None:
        raise ValueError("Unknown application")
    eligible = (
        current_rank >= application["minimum_priority_rank"]
        if application.get("department")
        else current_rank == application["required_rank"]
    )
    if not eligible:
        raise PermissionError("Your current group rank is not eligible for this application")
    if not isinstance(answers, list) or len(answers) != len(application["questions"]):
        raise ValueError("Answer every application question")
    if any(
        not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 500 for answer in answers
    ):
        raise ValueError("Each answer must contain 1–500 characters")
    return [answer.strip() for answer in answers]
