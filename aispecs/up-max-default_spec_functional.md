# Default maximum of `kankan up` (not implemented)

This changes [agents F§7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up), which says that an agent type named without a maximum gets 1. The [technical specification](up-max-default_spec_technical.md) describes how it is done.

## 1. The default maximum

An agent type named in `kankan up` without `:N` gets a maximum of **5** instances in its phase, instead of 1. For example, `kankan up integration=claude-sonnet46-medium` saves `claude-sonnet46-medium` for integration with a maximum of 5, and `kankan up integration=claude-sonnet46-medium:1` keeps a maximum of 1.

The maximum keeps the meaning of [agents F§6](v0.2/workflowagents_spec_functional.md#6-capacity-and-dispatch): a type has at most one working instance in a phase, and the extra instances only exist while others wait for the user. A higher default therefore lets up to five cards of a phase wait for the user at once for each type, while the number of cards worked on at the same time does not change.

The rules for `:N` stay the same: it must be a whole number of at least 1, and `teamreview` types take no maximum.

## 2. Saved configurations

The default applies only when a type is named in an `up` command. Maxima already saved keep their value:

- `kankan up` without arguments, `kankan start` and autostart use the saved maxima, so a project saved with the old default keeps 1 for those types.
- `kankan up` with arguments for some phases gives the default of 5 to the types named without `:N` in those phases only. The other phases keep their saved maxima.
- To move a saved type to the new default, name its phase again without `:N`.

## 3. The command that `kankan` prints

`kankan up`, `kankan start` and `kankan stop` print the `kankan up …` command that reproduces the saved configuration. In that command a type whose maximum is 5 appears without `:N`, and every other maximum is written out, including `:1`. Running the printed command again saves the same maxima.

## 4. Documentation

The user manual's section on starting agents says that the default is five, and its example names a type without `:N` only where five is meant. The command help and error messages that describe `<max>` stay as they are, since they do not state the default.

The statements of the v0.2 specification that give the default as 1 ([agents F§7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up) and [agents T§7.1](v0.2/workflowagents_spec_technical.md#71-kankan-up)) are superseded by this specification and revised when it is consolidated into `aispecs/v0.2/`.

## 5. Acceptance tests

1. In a project with no saved configuration, `kankan up analysis=A impl=B review=C integration=D` saves a maximum of 5 for each of the four types, and the printed command is `kankan up analysis=A impl=B review=C integration=D`.
2. `kankan up impl=B:1,E:3` saves 1 for `B` and 3 for `E`, and the printed command shows `impl=B:1,E:3`.
3. A project whose saved configuration has a maximum of 1 for every type keeps 1 after `kankan up` without arguments, after `kankan stop` and `kankan start`, and after a restart by autostart. The printed command shows each type with `:1`.
4. With that project, `kankan up review=C` changes the maximum of `C` in review to 5 and leaves the other phases at 1.
5. With a type saved at a maximum of 5, `kankan status` shows the maximum 5, and the dispatcher starts a second, third, fourth and fifth instance of that type in its phase only while the earlier ones wait for the user.
6. `kankan up impl=B:0` and `kankan up impl=B:x` are refused as before.

## 6. Out of scope

- Changing the maxima already saved in existing projects.
- A setting to choose the default maximum.
- The number of instances working at the same time for a type, which stays one per phase.
