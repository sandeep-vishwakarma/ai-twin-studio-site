"""Runs INSIDE the separate image environment (~/.aitwin/mflux, `mflux` + its own MLX), never imported by the
app: loads Z-Image-Turbo once and draws every scene of one video.

    python zimage_batch.py <model_dir> <jobs.json>     jobs: [{"prompt", "seed", "width", "height", "out"}, …]

Prints one line per finished image ("done <out>") so the caller can report progress.
"""

import json
import sys

from mflux.models.z_image.cli.z_image_turbo_generate import ZImageTurboCommand, build_parser


def main() -> None:
    model_dir, jobs_file = sys.argv[1], sys.argv[2]
    with open(jobs_file) as f:
        jobs = json.load(f)
    # mflux's parser reads sys.argv; give it the fixed options (sizes and prompts are set per image)
    sys.argv = [
        "mflux",
        "--model",
        model_dir,
        "--base-model",
        "z-image-turbo",
        "--prompt",
        "x",
        "--steps",
        "8",
    ]
    args = build_parser().parse_args()
    model = ZImageTurboCommand.load(args)
    for job in jobs:
        args.width, args.height = job["width"], job["height"]
        image = ZImageTurboCommand.generate(model, args, job["seed"], job["prompt"])
        image.save(path=job["out"], overwrite=True)
        print(f"done {job['out']}", flush=True)


if __name__ == "__main__":
    main()
