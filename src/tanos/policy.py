from dataclasses import dataclass

ADMINISTRATOR = 1151280432038555751
OVERWATCH = 1151280586850308177
REPRESENTATIVE = 1210226892570099752


def is_class_x(roles: set[int]) -> bool:
    """The Administrator has the same Class-X authority as Overwatch."""
    return bool({ADMINISTRATOR, OVERWATCH} & roles)


@dataclass(frozen=True)
class Permissions:
    propose: bool
    vote: bool
    veto: bool
    approve_publication: bool


def permissions(area: str, roles: set[int], department_role: int | None = None) -> Permissions:
    """Role membership only; Discord administrator permission grants no bypass."""
    from tanos.config import AREA_ROLES

    if area not in AREA_ROLES:
        raise ValueError("Unknown area")
    overwatch = is_class_x(roles)
    representative = REPRESENTATIVE in roles
    administrator = ADMINISTRATOR in roles
    if area == "class_x":
        propose = vote = overwatch
    elif area == "main_boa":
        vote = representative or overwatch
        propose = vote  # Main BoA submission routing is not implemented.
    else:
        eligible = department_role is not None and department_role in roles
        vote = eligible
        propose = administrator or (eligible and (representative or overwatch))
    return Permissions(propose, vote, overwatch, overwatch)
