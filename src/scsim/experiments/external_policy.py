"""Example synchronous policy using only the public decision interface."""
import argparse
import json
from pathlib import Path

from scsim.config_validation import ConfigError
from scsim.experiment_config import load_experiment, run_experiment, write_results


def policy_factory(description):
    """Illustrative order-up-to rule; not an RL or optimizer implementation."""
    policies = {node["id"]: node["replenishment"]
                for node in description["topology"]["nodes"] if "replenishment" in node}

    def policy(observation):
        actions = []
        for option in observation["available_actions"]["replenish"]:
            key = option["node"]
            position = observation["nodes"][key]["inventory_position"]
            rule = policies[key]
            if option["can_order"] and position <= rule["s"]:
                quantity = min(rule["S"] - position, option["max_quantity"])
                if quantity > 0:
                    actions.append({"type": "replenish", "node": key, "quantity": quantity})
        return actions

    return policy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, default=Path("configs/experiments/external_policy_paired.yaml"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ConfigError(f"Output directory already exists: {args.output}")
        result = run_experiment(load_experiment(args.experiment), policy_factory=policy_factory,
                                decision_interval=1, policy_id="demo_order_up_to_v1")
        write_results(result, args.output)
    except (ConfigError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({"episodes": len(result.episodes), "pairs": len(result.pairs),
                      "output": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
