# Agents: what AI assistants asked for

Kaiju can be used by AI assistants (Claude Code, Claude Desktop, the Gemini CLI) through its tools. **They can read everything and change almost nothing.** When an agent wants to change something, it describes the change and it waits here. Only this screen carries it out.

## Waiting for you

Each card is one requested change: what it is, who asked and when, a plain summary, and up to six examples ("and N more").

- **Apply…** asks once, saying how many things it touches and whether it can be undone, and then carries it out.
- **Bin** discards it.

| Request | What applying it does |
|---|---|
| **retire** / **restore** | Retires or restores the listed series (see *Upkeep*). |
| **retire_category** | Retires everything past due, or everything that looks discontinued, **as computed at the moment you apply**, so the count can differ from when it was asked. A past-due sweep asks you to type `overdue` first, as on Upkeep. |
| **assert** | Adds a link between two things to Kaiju's map as **yours**: a sourced claim. |
| **retract** | Withdraws such a link. It is marked as withdrawn, never deleted. |
| **promote_suggested** | Turns an agent's suggested link into one of yours. |
| **publish_canvas** | Writes a canvas into your notes folder (see *Canvases*). The note is outside Kaiju's undo. |

**Show an example queue** fills the panel with made-up cards, labelled as examples, so you can see what requests look like. Their buttons change nothing in Kaiju; the card just leaves the list.

## Links agents suggested

An agent that finds a relationship Kaiju does not hold can add it as a **suggestion**, without asking: **From**, **To**, **Type**, **Strength** and **Who**. Hover for the agent's note.

Suggestions are **never evidence**. They are kept in their own layer, ranked below every sourced link, and labelled as suggestions wherever they appear. Only you can promote one.

## What agents kept opening

The series and entities agents opened most in the past seven days. It is kept apart from what you open and **never changes what Today ranks first**.

## Connecting an agent

See *Setup*, step 5.
