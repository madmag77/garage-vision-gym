# Reference code

The code of the gym this guide comes from, **copied on 20 December 2026**. Read it, copy it, build on it.

- **It isn't maintained here.** It may be updated with a newer copy now and then. Pull requests that change it are
  closed automatically.
- **It isn't a product.** It was written for one garage. Expect to change things before it runs in yours.

| | |
|---|---|
| `vision/` | Reads the cameras, finds the body points, counts reps and measures form. **The most useful part.** Python |
| `core/` | The server: workouts, sets, weights, history and progress. Python, Postgres |
| `dashboard/` | The page on the TV. Svelte |
| `ios/` | The iPhone and Apple Watch apps, with the voice commands. Swift |
| `tv/` | Puts the TV to sleep and wakes it |
| `pi/` | The old front camera on a Raspberry Pi. Not used any more |
| `deploy/` | Docker Compose, settings and backups |

## Where to look first

| For | Read |
|---|---|
| The lines and rules of each exercise | `vision/src/gymvision/exercises.yaml` |
| How reps are counted | `vision/src/gymvision/counter.py`, then `live/counter.py` next to it |
| How the form metrics are calculated | `vision/src/gymvision/measures.py` |
| Combining two cameras | `vision/src/gymvision/fusion/` |
| The muscles each exercise works | `core/src/gymcore/exercise_guides.json`, from [Free Exercise DB](https://github.com/yuhonas/free-exercise-db) (Unlicense) |

## What was left out

- **The recorded sets,** and the tests that play them back. They show how one person moves. Make your own: see
  [tests](../tests/).
- **The design notes.** Some comments mention files in `docs/` or `experiments/` that aren't here.
- **Real passwords and addresses.** Settings to fill in are in `deploy/.env.example` and
  `ios/Local.xcconfig.example`.

The remaining tests of `vision/`, `tv/` and `pi/` need no camera or GPU: run `uv run pytest` in the folder. Many of the tests of
`core/` also want a Postgres database, and are skipped without one.

