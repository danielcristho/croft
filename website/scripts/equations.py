"""Renders the equations of the scaler model page as light and dark PNG files; run with `uv run --with matplotlib scripts/equations.py`."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent.parent / "public" / "equations"
EQUATIONS = {
    "request-rate": r"$\hat{\lambda}(t) \;=\; \dfrac{S(t)}{k}$",
    "need": r"$N(t) \;=\; \mathrm{clamp}\left(\left\lceil \dfrac{\hat{\lambda}(t)\, c}{q\, \rho} \right\rceil,\; 1,\; N_{\mathrm{max}}\right)$",
    "need-per-syscall": r"$N(t) \;=\; \mathrm{clamp}\left(\left\lceil \dfrac{S(t)\, \theta}{q\, \rho} \right\rceil,\; 1,\; N_{\mathrm{max}}\right), \qquad \theta = \dfrac{c}{k}$",
    "scale-up": r"$N(t-j) > R(t-j) \;\;\mathrm{for}\;\; j = 0, \ldots, n_{\mathrm{up}}-1 \quad\Rightarrow\quad R(t+1) = N(t)$",
    "window-maximum": r"$M(t) \;=\; \max_{0 \leq j < n_{\mathrm{down}}} \; N(t-j)$",
    "scale-down": r"$M(t) < R(t) \quad\Rightarrow\quad R(t+1) = M(t)$",
    "hpa": r"$R(t+1) \;=\; \left\lceil R(t)\, \dfrac{u(t)}{\rho} \right\rceil \qquad \mathrm{unless} \;\; \left| \dfrac{u(t)}{\rho} - 1 \right| \leq 0.1$",
    "same-rule": r"$u = \dfrac{\lambda\, c}{R\, q} \quad\Rightarrow\quad \left\lceil R\, \dfrac{u}{\rho} \right\rceil = \left\lceil \dfrac{\lambda\, c}{q\, \rho} \right\rceil$",
}
COLORS = {"light": "#17181c", "dark": "#f2f3f5"}
SIZE, DPI = 15, 288


def main() -> None:
    plt.rcParams["mathtext.fontset"] = "cm"
    OUT.mkdir(parents=True, exist_ok=True)
    for name, equation in EQUATIONS.items():
        for theme, color in COLORS.items():
            figure = plt.figure(figsize=(0.1, 0.1))
            figure.text(0, 0, equation, size=SIZE, color=color)
            path = OUT / f"{name}-{theme}.png"
            figure.savefig(path, dpi=DPI, transparent=True, bbox_inches="tight", pad_inches=0.04)
            plt.close(figure)
            print(path.relative_to(OUT.parent.parent))


if __name__ == "__main__":
    main()
