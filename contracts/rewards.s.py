S = Hash()


def store_split(value: list):
    assert isinstance(value, list), "Reward split must be a list."
    assert len(value) == 4, "Reward split must have 4 values."
    for item in value:
        assert isinstance(item, (int, decimal)) and not isinstance(item, bool), (
            "Reward split values must be numeric."
        )
        assert item >= 0, "Reward split values must be non-negative."
    assert sum(value) == 1, "Reward split must sum to 1."
    S["value"] = value


@construct
def seed(initial_split: list = [0.7, 0, 0, 0.3]):
    store_split(initial_split)


@export
def current_value():
    return S["value"]


@export
def set_value(new_value: list):
    assert ctx.caller == "validators", "Only validators can change rewards."
    store_split(new_value)
