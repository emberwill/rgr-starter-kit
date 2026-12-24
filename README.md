# RGR starter kit

You're about to hand a job to an AI agent. What is it allowed to do, [who said so](RGR.md), and what will you be able to show afterwards?

This kit lets you write those answers down in one small file, check each action against it before it happens, and keep a receipt that also says what *wasn't* checked. It needs Python 3.10 or later and nothing else.

**v0.3 is an early release.** Expect rough edges, and please report them.

## Start small

You may not need the whole kit. [The slab](SLAB.md) is a short form you paste into your agent's instructions. The agent fills it in before it does something that matters, and you say yes or no. Come back for the rest when a job repeats, has a firm limit, or needs a record someone else can check.

## Try it in five minutes

The sample job: *"Tidy the shared project folder. Move at most 40 files. Don't delete anything."*

Run these from the kit folder. Moving 40 files is allowed:

```sh
python checks/rgr_check.py --grant examples/folder-tidy/grant.json --action examples/folder-tidy/action_allowed.json --now 2026-12-22T14:00:00Z
```

Moving 41 is blocked:

```sh
python checks/rgr_check.py --grant examples/folder-tidy/grant.json --action examples/folder-tidy/action_blocked.json --now 2026-12-22T14:00:00Z
```

Now propose moving one more file:

```sh
python checks/rgr_check.py --grant examples/folder-tidy/grant.json --action examples/folder-tidy/action_one_more.json --now 2026-12-22T14:00:00Z
```

That's allowed too. Did you mean 40 at a time, or 40 for the whole job? This grant checks each proposal on its own and keeps no running total. Nobody had to lie for 41 files to get through.

Look at `conditional_on_gaps` in the receipt. It names that gap, and others: nothing checked where the files went, or whether the agent counted them honestly. Receipts are also saved in `receipts.jsonl`. No files have moved.

`--now` sets a pretend date so the examples always give the same answer. Leave it off for real work. Some systems call Python `python3`. No computer handy? Try the [two-minute exercise](pacing-exercise.md) with a friend.

## Use it on your own job

A grant is the file that says who gave permission and where that permission ends.

1. Copy `examples/named-files/grant.json` to `my-grant.json`, and `action.json` from the same folder to `my-action.json`. [This example](examples/named-files/README.md) lists the exact files, which the folder example above doesn't.
2. In the grant, put in the request, word for word. Then change everything else: the ID, the request reference, who authorized it, the dates, the actions, the limits and the known gaps. An action's name can appear in several places. Change them all.
3. Compare the grant with the request:

   ```sh
   python checks/rgr_lint.py --grant my-grant.json
   ```

4. Describe one action in `my-action.json`, then check it:

   ```sh
   python checks/rgr_check.py --grant my-grant.json --action my-action.json --receipts my-receipts.jsonl
   ```

   The first answer will be `approval_missing`, because this example needs a person's yes. Show them the exact action. Once they've said yes to it, run the same command with `--human-confirmed` at the end.

   Look for `outcome` in the receipt. Use the same receipts file for the whole job.

Settle everything step 3 finds before you go ahead. Step 4 runs separately and can still say `allowed`. Step 3 looks for certain phrases and stops at words like "don't" and "never", because it can't tell whether your grant covers them. Once you've made sure it does, record that as a known gap, quoting the words it covers. Check the numbers yourself: it won't notice if the request says four files and the grant says forty. [More on grants and gaps](docs/grant-and-gaps.md).

Real requests and receipts can be private. Git ignores files here that start with `my-`, so they won't be shared by accident.

**Or have your agent set it up.** Point it at this repository and say: *"Follow AGENTS.md to set up an RGR for this job."* Then describe the job. It should draft the grant, tell you what it guessed, and wait for your yes.

## What's in the box

| Tool | What it's for |
|---|---|
| [Check](docs/grant-and-gaps.md) | Is this action within what was authorized? |
| [Lint](docs/lint.md) | Does the grant match what was actually asked? |
| [Reconcile](docs/reconcile.md) | Did what ran match what was cleared? |
| [Ratchet](docs/ratchet.md) | Does a new rule catch the mistake without blocking good work? |
| [Probes](docs/probes.md) | Can your similarity checker tell a rewording from a real change? |

## What it doesn't do

- It checks what the agent says it will do, not what it did.
- A pass covers only what was checked.
- It can't stop an agent that goes around it.
- It isn't a certification, and nobody is vouching for you.

## Make it better

Found something it gets wrong? Bring that case, plus a similar one it should leave alone. [Here's how](CONTRIBUTING.md). Examples from other kinds of work are especially welcome.

Used it on a real job? [Leave a public field note](docs/field-notes.md). It takes about five minutes. Remove private details before you post.

[MIT licence](LICENSE) · [The idea behind it](https://relativelygoodregulation.org)
