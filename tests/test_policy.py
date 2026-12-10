import pytest

from tanos.config import AREA_ROLES, load_areas
from tanos.policy import ADMINISTRATOR, OVERWATCH, REPRESENTATIVE, permissions


@pytest.mark.parametrize("area,role", [(a, r) for a, r in AREA_ROLES.items() if r])
def test_department_rules(area, role):
    assert permissions(area, {role, REPRESENTATIVE}, role).vote
    assert permissions(area, {role, OVERWATCH}, role).propose
    assert not permissions(area, {OVERWATCH}, role).vote
    assert not permissions(area, {role}, role).propose
    admin = permissions(area, {ADMINISTRATOR}, role)
    assert admin.propose and not admin.vote


def test_class_x_and_publication():
    assert permissions("class_x", {ADMINISTRATOR}).vote
    assert permissions("class_x", {ADMINISTRATOR}).propose
    assert permissions("class_x", {OVERWATCH}).vote
    assert not permissions("class_x", {REPRESENTATIVE}).approve_publication
    assert permissions("class_x", {OVERWATCH}).approve_publication
    assert permissions("security", {OVERWATCH}).veto


@pytest.mark.parametrize("roles", [{REPRESENTATIVE}, {OVERWATCH}, {REPRESENTATIVE, OVERWATCH}])
def test_main_boa_either_role(roles):
    assert permissions("main_boa", roles).vote


def test_main_boa_administrator_has_class_x_access():
    assert permissions("main_boa", {ADMINISTRATOR}).vote


def test_area_configuration():
    data = load_areas("config/areas.json")
    assert len(data["areas"]) == 8
    assert len(data["channel_groups"]) == 8
    assert {a["channel_group"] for a in data["areas"].values()} == set(data["channel_groups"])


@pytest.mark.parametrize("area,department", AREA_ROLES.items())
def test_administrator_inherits_all_class_x_permissions(area, department):
    roles = set() if department is None else {department}
    admin = permissions(area, roles | {ADMINISTRATOR}, department)
    overwatch = permissions(area, roles | {OVERWATCH}, department)
    assert admin.vote == overwatch.vote
    assert admin.veto == overwatch.veto
    assert admin.approve_publication == overwatch.approve_publication
    assert admin.propose


def test_unrelated_roles_do_not_inherit_class_x_access():
    assert not permissions("class_x", {999}).propose
    assert not permissions("class_x", {999}).veto
    assert not permissions("class_x", {999}).approve_publication
