# Trend charts for the dashboard (Altair, interactive).
import altair as alt
import pandas as pd

PRESETS = {"7D": 7, "30D": 30, "90D": 90, "6M": 182, "1Y": 365, "All": None}


def choose_step(first, last):
    """How much to average, from how long the shown period is."""
    days = (last - first).days + 1
    if days <= 90:
        return "D", "%d %b"
    if days <= 366:
        return "W", "%d %b"
    return "MS", "%b %Y"


def to_long(df, columns, step):
    """One row per period and series: the mean, and the lowest and highest
    value inside the period (a band, so averaging never hides a spike)."""
    parts = []
    for column, label in columns.items():
        if column not in df or df[column].dropna().empty:
            continue
        grouped = (
            df.set_index("created_at")[column].dropna()
            .groupby(pd.Grouper(freq=step)).agg(["mean", "min", "max"])
            .dropna().reset_index()
        )
        grouped["series"] = label
        parts.append(grouped)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts).rename(columns={"created_at": "date"})


def trend(long, label_format, y_title, references=(), banded=False, height=300):
    x = alt.X(
        "date:T", title=None,
        axis=alt.Axis(format=label_format, labelFontSize=13, labelAngle=0,
                      labelOverlap=True, grid=False),
    )
    color = alt.Color(
        "series:N", title=None,
        scale=alt.Scale(range=["#2f6fed", "#e08a1e", "#1f9d8b", "#d64545"]),
        legend=alt.Legend(orient="bottom", labelFontSize=13, symbolSize=120),
    )
    y = alt.Y("mean:Q", title=y_title, scale=alt.Scale(zero=False),
              axis=alt.Axis(labelFontSize=13, titleFontSize=13))
    tips = [
        alt.Tooltip("date:T", title="Date", format="%d %b %Y"),
        alt.Tooltip("series:N", title="Series"),
        alt.Tooltip("mean:Q", title="Average", format=".1f"),
        alt.Tooltip("min:Q", title="Lowest", format=".1f"),
        alt.Tooltip("max:Q", title="Highest", format=".1f"),
    ]
    base = alt.Chart(long).encode(x=x, color=color)
    layers = []
    if banded:
        layers.append(base.mark_area(opacity=0.15).encode(
            y=alt.Y("min:Q", title=y_title), y2="max:Q"))
    layers.append(base.mark_line(strokeWidth=2.5).encode(y=y))
    layers.append(base.mark_point(size=45, filled=True).encode(y=y, tooltip=tips))
    for value, name in references:
        ref = pd.DataFrame({"y": [value], "name": [name]})
        layers.append(
            alt.Chart(ref).mark_rule(strokeDash=[5, 4], color="#8a94a6")
            .encode(y="y:Q", tooltip=["name:N"])
        )
    return alt.layer(*layers).properties(height=height).interactive(bind_y=False)


def sparkline(values, color="#2f6fed", height=48):
    """A tiny trend line with no axes, for the home cards."""
    data = pd.DataFrame({"i": range(len(values)), "v": values})
    return (
        alt.Chart(data)
        .mark_area(line={"color": color}, color=color, opacity=0.12)
        .encode(x=alt.X("i:Q", axis=None),
                y=alt.Y("v:Q", axis=None, scale=alt.Scale(zero=False)))
        .properties(height=height)
        .configure_view(strokeWidth=0)
    )
