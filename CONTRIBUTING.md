# Contributing

Bring one case the kit gets wrong and one similar case it should leave alone. Try this pair from the kit folder:

```sh
python checks/rgr_ratchet.py replay --draft examples/ratchet-draft
```

The first case asks the lint to catch “Never move the payroll files.” The second asks it to leave “Move the payroll files.” alone. Both pass with the current rules. Copy the pair to your own draft folder and edit the requests and expectations. Run the pair before changing a rule, then run it again and replay the full catalogue after the change. The [ratchet guide](docs/ratchet.md) explains the fixture fields and the compare command.

Loosening a rule is as welcome as tightening one. Examples from other kinds of work are especially useful. Disagreement with the approach is welcome too. Describe the setting and the trade-off, using synthetic or redacted material that others can replay.

Posting the two cases in an issue is enough. The maintainer handles the ledger. If you also have a change, include its before and after results in a pull request. [Issues](https://github.com/emberwill/rgr-starter-kit/issues) · [Pull requests](https://github.com/emberwill/rgr-starter-kit/pulls)
