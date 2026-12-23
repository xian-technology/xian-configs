"""Protocol upgrades and cancels approved through the governance contract.

Governance only records an approval: it marks ``protocol_changes[block, id]``
and the node applies the record to the execution schedule at the end of that
block. These tests also hand the stored record to vm-core's
``schedule_apply_governance`` the way both node apps do.
"""

import json

import pytest
import xian_vm_core
from test_system_contract_authorization import (
    NODE1,
    NODE2,
    NODE3,
    _deploy_validators,
    client as client,
    submit_contract,
)
from xian_runtime_types.time import Datetime

COMPONENTS = xian_vm_core.protocol_components(xian_vm_core.NEWEST_RELEASE_PROTOCOL)
LOCAL_UPGRADE_SEED = {
    "min_upgrade_delay_blocks": 40,
    "emergency_upgrade_delay_blocks": 20,
    "upgrade_lead_floor_blocks": 20,
}
PUBLIC_UPGRADE_SEED = {
    "min_upgrade_delay_blocks": 1_209_600,
    "emergency_upgrade_delay_blocks": 86_400,
    "upgrade_lead_floor_blocks": 10_000,
}
RECORD_FIELDS = ("kind", "status", "protocol", "activation_height", "components")


def at(block_num):
    return {"now": Datetime(2026, 1, 1), "block_num": block_num}


def deploy_governance(client, nodes=(NODE1, NODE2), **seed):
    _deploy_validators(client, {"genesis_nodes": list(nodes)})
    return submit_contract(
        client,
        "governance",
        "governance.s.py",
        {"membership_contract_name": "validators", **LOCAL_UPGRADE_SEED, **seed},
    )


@pytest.fixture
def governance(client):
    return deploy_governance(client)


def upgrade(governance, *, block_num=100, signer=NODE1, **kwargs):
    arguments = {
        "protocol": 2,
        "components": dict(COMPONENTS),
        "activation_height": block_num + 40,
        **kwargs,
    }
    return governance.propose_protocol_upgrade(
        signer=signer, environment=at(block_num), **arguments
    )


def approve(governance, proposal_id, *, block_num=101):
    return governance.vote(
        proposal_id=proposal_id, support=True, signer=NODE2, environment=at(block_num)
    )


def node_record(client, proposal_id):
    """The record both node apps build from ``governance.proposals`` (§3.6)."""
    driver = client.raw_driver
    record = {
        field: driver.get(f"governance.proposals:{proposal_id}:{field}")
        for field in RECORD_FIELDS
    }
    return json.dumps(record)


def genesis_schedule():
    return xian_vm_core.initial_schedule_json(1, min_lead_blocks=20, cancel_cutoff_blocks=5)


def test_seed_defaults_are_the_public_upgrade_lead_times(client):
    _deploy_validators(client, {"genesis_nodes": [NODE1]})
    governance = submit_contract(
        client, "governance", "governance.s.py", {"membership_contract_name": "validators"}
    )
    for key, value in PUBLIC_UPGRADE_SEED.items():
        assert governance.metadata[key] == value


@pytest.mark.parametrize(
    "seed, message",
    [
        ({"upgrade_lead_floor_blocks": 0}, "upgrade_lead_floor_blocks must be positive"),
        ({"emergency_upgrade_delay_blocks": 19}, "below the upgrade lead floor"),
        ({"min_upgrade_delay_blocks": 19}, "below the emergency upgrade delay"),
    ],
)
def test_seed_orders_the_upgrade_lead_times(client, seed, message):
    with pytest.raises(AssertionError, match=message):
        deploy_governance(client, **seed)


def test_seed_accepts_equal_lead_times_down_to_one_block(client):
    one_block = dict.fromkeys(PUBLIC_UPGRADE_SEED, 1)
    governance = deploy_governance(client, **one_block)
    for key in one_block:
        assert governance.metadata[key] == 1


def test_last_vote_can_reach_the_exact_threshold_after_a_no(client):
    governance = deploy_governance(
        client,
        nodes=(NODE1, NODE2, NODE3),
        approval_threshold_numerator=2,
        approval_threshold_denominator=3,
    )
    proposal = upgrade(governance)
    assert proposal["required_yes_votes"] == governance.required_votes_for() == 2
    assert proposal["required_yes_weight"] == governance.required_vote_weight_for()

    pending = governance.vote(
        proposal_id=1, support=False, signer=NODE2, environment=at(101)
    )
    assert pending["status"] == "pending"
    possible = pending["total_weight_snapshot"] - pending["no_weight"]
    assert possible == pending["required_yes_weight"]
    assert client.raw_driver.get("governance.protocol_changes:101:1") is None

    result = governance.vote(
        proposal_id=1,
        support=True,
        signer=NODE3,
        environment=at(102),
        return_full_output=True,
    )
    assert result["status_code"] == 0, result["result"]
    approved = result["result"]
    assert approved["status"] == "approved"
    assert approved["yes_weight"] == approved["required_yes_weight"]
    assert client.raw_driver.get("governance.protocol_changes:102:1") is True
    vote = result["events"][0]
    assert vote["event"] == "ProposalVoted"
    assert vote["data_indexed"] == {"proposal_id": 1, "voter": NODE3, "vote": "yes"}
    assert vote["data"] == {"yes_votes": 2, "no_votes": 1}


def test_an_approved_upgrade_marks_its_block_and_is_scheduled_by_the_node(
    client, governance
):
    proposal = upgrade(governance, summary="P2", uri="https://example.invalid/p2")
    assert proposal["kind"] == "protocol_upgrade"
    assert proposal["status"] == "pending"
    assert proposal["protocol"] == 2
    assert proposal["components"] == COMPONENTS
    assert proposal["activation_height"] == 140
    assert proposal["uri"] == "https://example.invalid/p2"
    assert client.raw_driver.get("governance.protocol_changes:100:1") is None

    result = governance.vote(
        proposal_id=1,
        support=True,
        signer=NODE2,
        environment=at(101),
        return_full_output=True,
    )

    assert result["status_code"] == 0, result["result"]
    assert result["result"]["status"] == "approved"
    assert client.raw_driver.get("governance.protocol_changes:101:1") is True
    events = {event["event"]: event for event in result["events"]}
    assert events["ProtocolChangeApproved"]["data_indexed"] == {
        "proposal_id": 1,
        "kind": "protocol_upgrade",
        "protocol": 2,
    }
    assert events["ProtocolChangeApproved"]["data"] == {"activation_height": 140}
    assert "ProposalExecuted" not in events

    text, statuses, refusals = xian_vm_core.schedule_apply_governance(
        genesis_schedule(), height=101, records=[(1, node_record(client, 1))]
    )
    assert statuses == [(1, "scheduled")]
    assert refusals == []
    entry = json.loads(text)["entries"][1]
    assert entry == {
        "from_height": 140,
        "protocol": 2,
        "components": COMPONENTS,
        "proposal_id": 1,
    }


def test_an_approved_cancel_removes_the_upcoming_upgrade(client, governance):
    upgrade(governance)
    approve(governance, 1)
    schedule, _, _ = xian_vm_core.schedule_apply_governance(
        genesis_schedule(), height=101, records=[(1, node_record(client, 1))]
    )

    proposal = governance.propose_protocol_cancel(
        protocol=2, summary="stop P2", signer=NODE1, environment=at(110)
    )
    assert proposal["kind"] == "protocol_cancel"
    assert proposal["emergency"] is False
    assert proposal["protocol"] == 2
    assert proposal["activation_height"] is None
    assert proposal["components"] is None
    result = governance.vote(
        proposal_id=2,
        support=True,
        signer=NODE2,
        environment=at(111),
        return_full_output=True,
    )

    assert client.raw_driver.get("governance.protocol_changes:111:2") is True
    events = {event["event"]: event for event in result["events"]}
    assert events["ProtocolChangeApproved"]["data"] == {"activation_height": 0}
    text, statuses, refusals = xian_vm_core.schedule_apply_governance(
        schedule, height=111, records=[(2, node_record(client, 2))]
    )
    assert statuses == [(2, "applied"), (1, "cancelled")]
    assert refusals == []
    assert text == genesis_schedule()


@pytest.mark.parametrize("emergency, delay", [(False, 40), (True, 20)])
def test_the_activation_height_honours_the_selected_delay(governance, emergency, delay):
    with pytest.raises(AssertionError, match="activation_height is too soon"):
        upgrade(governance, activation_height=100 + delay - 1, emergency=emergency)

    proposal = upgrade(governance, activation_height=100 + delay, emergency=emergency)
    assert proposal["emergency"] is emergency


def test_an_emergency_proposal_uses_the_emergency_threshold(client):
    governance = deploy_governance(
        client,
        nodes=(NODE1, NODE2, NODE3),
        approval_threshold_numerator=1,
        approval_threshold_denominator=1,
        emergency_threshold_numerator=2,
        emergency_threshold_denominator=3,
    )
    normal = upgrade(governance)
    emergency = governance.propose_protocol_cancel(
        protocol=2, emergency=True, signer=NODE1, environment=at(100)
    )
    assert normal["required_yes_votes"] == 3
    assert emergency["required_yes_votes"] == 2


ABI_INT = "ABI value must be <class 'int'>"


@pytest.mark.parametrize(
    "changes, error, message",
    [
        ({"protocol": 1}, AssertionError, "protocol must be at least 2"),
        ({"protocol": True}, TypeError, ABI_INT),
        ({"protocol": "2"}, TypeError, ABI_INT),
        ({"emergency": "false"}, AssertionError, "emergency must be a boolean"),
        ({"activation_height": True}, TypeError, ABI_INT),
        ({"activation_height": "140"}, TypeError, ABI_INT),
        ({"components": ["xvm-execution-23"]}, AssertionError, "components must name exactly"),
        (
            {"components": {**COMPONENTS, "extra": "x"}},
            AssertionError,
            "components must name exactly",
        ),
        (
            {"components": {k: v for k, v in COMPONENTS.items() if k != "state_root"}},
            AssertionError,
            "components must name exactly",
        ),
        (
            {
                "components": {
                    **{k: v for k, v in COMPONENTS.items() if k != "state_root"},
                    "state_roots": "xian-state-root-v4",
                }
            },
            AssertionError,
            "components must name exactly",
        ),
        ({"components": {**COMPONENTS, "state_root": ""}}, AssertionError, "non-empty text"),
        ({"components": {**COMPONENTS, "state_root": 4}}, AssertionError, "non-empty text"),
    ],
)
def test_upgrade_proposals_reject_malformed_arguments(governance, changes, error, message):
    with pytest.raises(error, match=message):
        upgrade(governance, **changes)
    assert governance.proposal_count.get() == 0


@pytest.mark.parametrize(
    "changes, error, message",
    [
        ({"protocol": 1}, AssertionError, "protocol must be at least 2"),
        ({"protocol": False}, TypeError, ABI_INT),
        ({"emergency": 1}, AssertionError, "emergency must be a boolean"),
    ],
)
def test_cancel_proposals_reject_malformed_arguments(governance, changes, error, message):
    with pytest.raises(error, match=message):
        governance.propose_protocol_cancel(
            **{"protocol": 2, **changes}, signer=NODE1, environment=at(100)
        )
    assert governance.proposal_count.get() == 0


def test_only_members_can_propose_protocol_changes(governance):
    with pytest.raises(AssertionError, match="Only members can govern"):
        upgrade(governance, signer="alice")
    with pytest.raises(AssertionError, match="Only members can govern"):
        governance.propose_protocol_cancel(protocol=2, signer="alice", environment=at(100))


def test_protocol_change_exports_fit_the_transaction_chi_limit(governance):
    def metered(function, **kwargs):
        result = function(
            **kwargs,
            environment=at(100),
            metering=True,
            chi=200_000,
            return_full_output=True,
        )
        assert result["status_code"] == 0, result["result"]
        return result["chi_used"]

    costs = {
        "propose_protocol_upgrade": metered(
            governance.propose_protocol_upgrade,
            protocol=2,
            components=dict(COMPONENTS),
            activation_height=140,
            signer=NODE1,
        ),
        "propose_protocol_cancel": metered(
            governance.propose_protocol_cancel, protocol=2, signer=NODE1
        ),
        "approving vote": metered(
            governance.vote, proposal_id=1, support=True, signer=NODE2
        ),
    }
    # Pin the order of magnitude: a member can always afford these calls.
    print(f"protocol change chi: {costs}")
    assert all(0 < chi < 20_000 for chi in costs.values()), costs
