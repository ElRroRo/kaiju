# Spillover: who passes shocks to whom

Spillover (`/spillover`) measures how much of the surprise in one economy's numbers is foreshadowed by surprises in another's. It covers about 140 monthly series across countries and indicator families.

**Forecastability, not causation.** The page says it at the top and the bottom, and so does this manual. "A sends to B" means past surprises in A helped predict B's surprises. Both may follow a third thing.

## The method in plain words

Kaiju fits one model to all the series at once: each series' next value depends on the last two months of every series (a vector autoregression with two lags, kept estimable by penalising small coefficients). It then asks, for each series: **of the error in a 12-month-ahead forecast, how much traces back to surprises in each other series?** That split is the *forecast-error variance decomposition* (the generalized form, which does not depend on the order the series are listed in). This is the Diebold–Yilmaz connectedness method.

From that split come three numbers per series, all in percent:

- **Receives** (*from*): the share of its forecast error that comes from other series. At most about 100.
- **Sends** (*to*): the sum of the shares it contributes to every other series. It can exceed 100.
- **Net** = sends − receives. **Positive is a net sender, negative a net receiver.**

**Total connectedness** is the average share coming from others, across all series: how much of the system's surprise is shared rather than home-grown.

The panel is chosen to avoid double counting: series whose correlation with one already in is 0.85 or more (either sign) count as duplicates, and no one family of indicators may take more than 37 places, a quarter of the 150 the panel aims for. The result is stored and refreshed weekly, by Sunday's refit. The page does not follow the rewind date.

## The top bar

"Total connectedness **88.1%** over 139 series; total connectedness is 93.5% against a 93.1% median over 33 rolling windows since 2018…".

The first figure is for the whole sample. The second is for the latest 10-year window, beside its typical value. A latest value above the median means shocks are more shared now than usual.

## Who sends, who receives (map)

- Countries are coloured as **net senders** or **net receivers**, deeper for a larger net, from the series shown.
- **Lines** are the strongest directed links between places, wider for a larger share. Each bows to one side, so A→B and B→A separate. The lines carry no arrowheads: hover a line for its direction ("Iceland prices → Ecuador prices: 11.5%"). **Links** switches them off.
- Click a country to filter the rest of the page to it; **Every place** clears the filter. Click a line to read it.

## The spillover (top right)

- **The big number and sparkline** are total connectedness in each rolling window, the latest one labelled, with a dotted line at the median.
- **A selected link** reads: "11.5% of the 12-month forecast-error variance of *Ecuador prices* is attributed to shocks in *Iceland prices*. That is forecastability, not proof that one moves the other." Small charts show both series, other links between the same pair of places, and other strong links from the same series.

## Net senders and receivers

The series that send most (top) and receive most (bottom), with a bar either side of zero and the net in percentage points. Hover for sends and receives separately. Over all series the nets sum to zero; only the extremes are listed.

## Between families

A grid: each **row** family's forecast error, split by the **column** family it comes from. Rows add up to 100. The diagonal is the share that stays within the family, including each series' own share. Darker is larger. Read along a row: "of the surprise in prices, 24% is prices' own, 16% comes from energy…".

## Strongest links

The largest directed links, **From**, **To** and **Share** (only links of 1% and more are kept). Click a row to read it in the panel above.
