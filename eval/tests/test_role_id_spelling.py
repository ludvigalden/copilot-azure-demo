"""Two listings of one assignment may spell the role id differently, only so."""

import authority_state as a

SUB = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
GUID = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
OTHER_GUID = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
TAIL = "/providers/Microsoft.Authorization/roleDefinitions/"
MG = "/providers/Microsoft.Management/managementGroups/root"
RG = f"/subscriptions/{SUB}/resourceGroups/rg"
SUBSCRIPTION = f"/subscriptions/{SUB}"


def same(first, first_at, second, second_at, **extra):
    one = {"roleDefinitionId": first, "principalId": "p"}
    two = {"roleDefinitionId": second, "principalId": "p"} | extra
    return a.comparable(one, first_at, SUB) == a.comparable(two, second_at, SUB)


def test_no_prefix_and_the_subscription_prefix_are_one_role():
    assert same(TAIL + GUID, MG, SUBSCRIPTION + TAIL + GUID, SUBSCRIPTION)


def test_a_resource_group_listing_may_carry_the_subscription_prefix():
    assert same(TAIL + GUID, MG, SUBSCRIPTION + TAIL + GUID, RG)


def test_the_guid_ignores_letter_case_only():
    assert same(TAIL + GUID, MG, SUBSCRIPTION + TAIL + GUID.upper(), SUBSCRIPTION)
    assert not same(TAIL + GUID, MG, SUBSCRIPTION + TAIL + OTHER_GUID, SUBSCRIPTION)


def test_every_other_field_stays_strict():
    assert not same(
        TAIL + GUID, MG, SUBSCRIPTION + TAIL + GUID, SUBSCRIPTION, principalId="q"
    )


def test_another_subscriptions_prefix_refuses():
    assert not same(TAIL + GUID, MG, f"/subscriptions/{OTHER}" + TAIL + GUID, RG)


def test_a_resource_group_prefix_refuses():
    assert not same(TAIL + GUID, MG, RG + TAIL + GUID, RG)


def test_a_subscription_prefix_on_a_management_group_listing_refuses():
    assert not same(TAIL + GUID, SUBSCRIPTION, SUBSCRIPTION + TAIL + GUID, MG)
