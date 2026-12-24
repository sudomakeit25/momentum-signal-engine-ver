import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "expo-router";
import { useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import {
  api,
  BreadthResponse,
  Cyclical,
  DarkPoolScanRow,
  IntradayPattern,
  OptionsFlowScanRow,
  RegimeResponse,
  SectorFlow,
  SignalSummary,
  SqueezeCandidate,
} from "../../src/lib/api";
import { actionLabel, entryPrice, planLabel, recoveryLabel } from "../../src/lib/intradayLabels";
import { nyStamp } from "../../src/lib/format";
import { isLive, newestDetection } from "../../src/lib/patternStatus";
import {
  btcHeadline,
  btcPollMs,
  btcRecordLine,
  btcStockLine,
  groupStocks,
  marketHeadline,
  type OpenGroup,
} from "../../src/lib/btcOpen";
import {
  SORT_LABEL,
  bigDays,
  bigDetail,
  bigPickLine,
  avgTypical,
  afterCosts,
  costLine,
  leftOutLines,
  nightSizes,
  pickLine,
  recordLine,
  signedPct,
  upNights,
  MARKET_SORT_LABEL,
  chanceLine,
  marketFlags,
  marketLine,
  marketReturns,
  marketSummary,
  type OvernightSort,
  type WholeMarketSort,
} from "../../src/lib/gapStats";
import { colors, radius, spacing } from "../../src/lib/theme";

// The first element of every query key this tab uses.
const MARKET_TAB_KEYS = new Set([
  "breadth", "regime", "sector-flow", "top-signals", "dark-pool", "options-flow", "ipos", "intraday-patterns",
  "cyclicals", "short-squeeze", "btc-open", "overnight-picks", "overnight-screen", "whole-market",
]);

export default function MarketScreen() {
  const queryClient = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);
  const breadth = useQuery({
    queryKey: ["breadth"],
    queryFn: api.breadth,
  });
  const regime = useQuery({
    queryKey: ["regime"],
    queryFn: api.regime,
  });
  const sectors = useQuery({
    queryKey: ["sector-flow"],
    queryFn: api.sectorFlow,
  });
  const signals = useQuery({
    queryKey: ["top-signals"],
    queryFn: () => api.topSignals(15),
  });
  const darkPool = useQuery({
    queryKey: ["dark-pool"],
    queryFn: () => api.darkPoolScan(8),
  });
  const optionsFlow = useQuery({
    queryKey: ["options-flow"],
    queryFn: () => api.optionsFlowScan(8),
  });
  const ipos = useQuery({
    queryKey: ["ipos"],
    queryFn: api.ipoCalendar,
  });
  const intraday = useQuery({
    queryKey: ["intraday-patterns"],
    queryFn: api.intradayPatterns,
    refetchInterval: 60_000,
  });
  const cyclicals = useQuery({
    queryKey: ["cyclicals"],
    queryFn: api.cyclicals,
    refetchInterval: 10 * 60_000,
  });
  const squeeze = useQuery({
    queryKey: ["short-squeeze"],
    queryFn: api.shortSqueeze,
    refetchInterval: 10 * 60_000,
  });

  return (
    <SafeAreaView style={styles.container} edges={["top"]}>
      <View style={styles.header}>
        <Text style={styles.title}>Market</Text>
        <Text style={styles.subtitle}>Breadth, regime, sectors, flow.</Text>
      </View>
      <ScrollView
        // Pull down to ask for everything on this tab again: there was no
        // way to reload a card but killing the app.
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            tintColor={colors.primary}
            onRefresh={async () => {
              setRefreshing(true);
              try {
                // this tab's cards only: with no filter the pull repeated every
                // request in the app (the Scanner's scan too) and its spinner
                // waited for the slowest of them
                await queryClient.invalidateQueries({
                  predicate: (q) => MARKET_TAB_KEYS.has(String(q.queryKey[0])),
                });
              } finally {
                setRefreshing(false);
              }
            }}
          />
        }
        contentContainerStyle={styles.scrollContent}
        showsVerticalScrollIndicator={false}
      >
        {(() => {
          // A card whose request failed draws nothing, so with the server
          // down this tab was a few lines and no word of why.
          // (the IPO request was left out: with only it down, its card read as no IPOs and nothing said why)
          const all = [breadth, regime, sectors, signals, darkPool, optionsFlow, ipos, intraday, cyclicals, squeeze];
          const failed = all.filter((q) => q.isError && q.data === undefined).length;
          return failed > 0 ? (
            <View style={[styles.card, { borderColor: colors.amber, borderWidth: 1 }]}>
              <Text style={{ color: colors.amber, fontSize: 12 }}>
                {failed} of {all.length} cards could not be loaded. Pull down to try again.
              </Text>
            </View>
          ) : null;
        })()}
        <IntradayCard
          data={intraday.data?.patterns ?? []}
          loading={intraday.isLoading}
          checkedAt={Math.max(intraday.dataUpdatedAt, intraday.errorUpdatedAt)}
        />
        <SqueezeCard
          data={squeeze.data ?? []}
          loading={squeeze.isLoading}
        />
        <TonightCard />
        <BtcOpenCard group="crypto" />
        <BtcOpenCard group="space" />
        <OvernightCard />
        <WholeMarketCard />
        <BigMoversCard />
        <CyclicalsCard
          data={cyclicals.data?.cyclicals ?? []}
          loading={cyclicals.isLoading}
        />
        <RegimeCard data={regime.data} loading={regime.isLoading} />
        <BreadthCard data={breadth.data} loading={breadth.isLoading} />
        <SectorCard data={sectors.data} loading={sectors.isLoading} />
        <SignalsCard data={signals.data} loading={signals.isLoading} />
        <DarkPoolCard data={darkPool.data} loading={darkPool.isLoading} />
        <OptionsFlowCard
          data={optionsFlow.data}
          loading={optionsFlow.isLoading}
        />
        <IpoCard
          upcoming={ipos.data?.upcoming ?? []}
          recent={ipos.data?.recent ?? []}
          loading={ipos.isLoading}
        />
      </ScrollView>
    </SafeAreaView>
  );
}

function IntradayCard({
  data,
  loading,
  checkedAt,
}: {
  data: IntradayPattern[];
  loading: boolean;
  // when the list was last asked for (a failed ask counts): "now", without reading the clock while drawing
  checkedAt: number;
}) {
  if (loading) return <CardSkeleton title="INTRADAY REVERSALS" />;
  if (!data || data.length === 0) {
    // Hide entirely outside market hours / before any patterns are
    // detected. Avoids a stale empty card sitting at the top of the tab.
    return null;
  }
  // The stored batch has no expiry: on a Saturday, or at 20:00, this card
  // listed Friday's last patterns with BUY and SELL tags and nothing said
  // when they were seen.
  const newest = newestDetection(data);
  const live = isLive(newest, checkedAt);
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>INTRADAY REVERSALS</Text>
      <Text style={[styles.muted, { fontSize: 11, marginBottom: 4 }, !live && { color: colors.amber, fontWeight: "700" }]}>
        {live
          ? `as of ${nyStamp(newest ? new Date(newest).toISOString() : null)} · prices 15 min behind`
          : `Not live: from the last session${newest ? ` (${nyStamp(new Date(newest).toISOString())})` : ""}`}
      </Text>
      {data.slice(0, 10).map((p, i) => {
        const glyph = patternGlyph(p.pattern_type);
        const action = actionLabel(p);
        const actionColor = action === "BUY" ? colors.bullish : colors.bearish;
        return (
          <Link
            key={`${p.symbol}-${p.pattern_type}-${i}`}
            href={`/instrument/${p.symbol}`}
            asChild
          >
            <Pressable
              style={({ pressed }) => [
                {
                  paddingVertical: 6,
                  borderBottomWidth: 1,
                  borderBottomColor: colors.borderSubtle,
                },
                pressed && { opacity: 0.6 },
              ]}
            >
              <View style={styles.row}>
                <View style={{ flexDirection: "row", gap: spacing.sm }}>
                  <Text style={[styles.mono, { color: actionColor, fontWeight: "700" }]}>
                    {glyph}
                  </Text>
                  <Text style={styles.mono}>{p.symbol}</Text>
                </View>
                <Text style={styles.mono}>${entryPrice(p).toFixed(2)}</Text>
              </View>
              <Text style={[styles.muted, { fontSize: 11, marginTop: 2 }]}>
                {patternLabel(p.pattern_type)} ·{" "}
                <Text style={{ color: actionColor, fontWeight: "700" }}>{action}</Text> · move{" "}
                {p.move_pct >= 0 ? "+" : ""}
                {p.move_pct.toFixed(1)}% · {recoveryLabel(p)}
                {planLabel(p) ? ` · ${planLabel(p)}` : ""}
              </Text>
            </Pressable>
          </Link>
        );
      })}
    </View>
  );
}

function patternGlyph(t: string): string {
  switch (t) {
    case "v_reversal":
      return "V↑";
    case "inverted_v":
      return "Λ↓";
    case "breakdown":
      return "↓↓";
    case "breakout":
      return "↑↑";
    case "gap_recovery":
      return "G↑";
    default:
      return "";
  }
}

function patternLabel(t: string): string {
  switch (t) {
    case "v_reversal":
      return "V-reversal";
    case "inverted_v":
      return "Inverted V";
    case "breakdown":
      return "Breakdown";
    case "breakout":
      return "Breakout";
    case "gap_recovery":
      return "Gap recovery";
    default:
      return t;
  }
}

function SqueezeCard({
  data,
  loading,
}: {
  data: SqueezeCandidate[];
  loading: boolean;
}) {
  if (loading) return <CardSkeleton title="SHORT SQUEEZE" />;
  if (!data || data.length === 0) return null;
  const settlement = data[0]?.settlement_date;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>
        SHORT SQUEEZE{settlement ? ` · SI ${settlement}` : ""}
      </Text>
      {data.slice(0, 10).map((c) => {
        const scoreColor =
          c.squeeze_score >= 70
            ? colors.bearish
            : c.squeeze_score >= 50
            ? colors.amber
            : colors.textMuted;
        return (
          <Link key={c.symbol} href={`/instrument/${c.symbol}`} asChild>
            <Pressable
              style={({ pressed }) => [
                {
                  paddingVertical: 8,
                  borderBottomWidth: 1,
                  borderBottomColor: colors.borderSubtle,
                },
                pressed && { opacity: 0.6 },
              ]}
            >
              <View style={styles.row}>
                <View style={{ flexDirection: "row", gap: 8, alignItems: "center" }}>
                  <Text style={styles.mono}>{c.symbol}</Text>
                  <Text style={[styles.muted, { fontSize: 11 }]}>
                    ${c.price.toFixed(2)}
                  </Text>
                </View>
                <Text style={{ color: scoreColor, fontSize: 14, fontWeight: "700" }}>
                  {c.squeeze_score.toFixed(0)}
                </Text>
              </View>
              <View style={[styles.row, { marginTop: 4 }]}>
                <Text style={[styles.muted, { fontSize: 10 }]}>
                  {c.days_to_cover.toFixed(1)}d to cover · SI{" "}
                  {c.si_change_pct >= 0 ? "+" : ""}
                  {c.si_change_pct.toFixed(1)}%
                </Text>
                <Text style={{ color: colors.bullish, fontSize: 10 }}>
                  +{c.price_change_5d.toFixed(1)}% 5d
                </Text>
              </View>
            </Pressable>
          </Link>
        );
      })}
    </View>
  );
}

function CyclicalsCard({
  data,
  loading,
}: {
  data: Cyclical[];
  loading: boolean;
}) {
  if (loading) return <CardSkeleton title="CYCLICALS" />;
  if (!data || data.length === 0) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>
        CYCLICALS · MEAN REVERSION
      </Text>
      {data.slice(0, 10).map((c) => {
        const biasColor =
          c.bias === "BUY"
            ? colors.bullish
            : c.bias === "SELL"
            ? colors.bearish
            : colors.textMuted;
        return (
          <Link
            key={c.symbol}
            href={`/instrument/${c.symbol}`}
            asChild
          >
            <Pressable
              style={({ pressed }) => [
                {
                  paddingVertical: 8,
                  borderBottomWidth: 1,
                  borderBottomColor: colors.borderSubtle,
                },
                pressed && { opacity: 0.6 },
              ]}
            >
              <View style={styles.row}>
                <View style={{ flexDirection: "row", gap: 8, alignItems: "center" }}>
                  <Text style={styles.mono}>{c.symbol}</Text>
                  <Text
                    style={{
                      color: biasColor,
                      fontSize: 10,
                      fontWeight: "700",
                      borderWidth: 1,
                      borderColor: biasColor,
                      paddingHorizontal: 4,
                      paddingVertical: 1,
                      borderRadius: 3,
                    }}
                  >
                    {c.bias}
                  </Text>
                </View>
                <Text style={styles.mono}>${c.current_price.toFixed(2)}</Text>
              </View>
              {/* Range position bar */}
              <View style={{ height: 4, marginTop: 6, backgroundColor: colors.bgCard, borderRadius: 2 }}>
                <View
                  style={{
                    position: "absolute",
                    top: 0,
                    height: 4,
                    width: 4,
                    left: `${c.range_position * 100}%`,
                    backgroundColor: colors.primary,
                    borderRadius: 2,
                  }}
                />
              </View>
              <View style={[styles.row, { marginTop: 4 }]}>
                <Text style={[styles.muted, { fontSize: 10 }]}>
                  ${c.range_low.toFixed(2)} – ${c.range_high.toFixed(2)}
                </Text>
                <Text style={[styles.muted, { fontSize: 10 }]}>
                  {c.cycles}x · {c.mean_amplitude_pct.toFixed(1)}% · score {(c.cyclical_score * 100).toFixed(0)}
                </Text>
              </View>
            </Pressable>
          </Link>
        );
      })}
    </View>
  );
}

function RegimeCard({
  data,
  loading,
}: {
  data: RegimeResponse | undefined;
  loading: boolean;
}) {
  if (loading) return <CardSkeleton title="REGIME" />;
  if (!data) return null;
  const biasColor =
    data.recommendation?.bias === "long"
      ? colors.bullish
      : data.recommendation?.bias === "short"
      ? colors.bearish
      : colors.amber;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>REGIME</Text>
      <Text style={styles.big}>{data.regime?.replace(/_/g, " ")}</Text>
      {data.description && (
        <Text style={styles.muted}>{data.description}</Text>
      )}
      <View style={styles.row}>
        <Text style={styles.muted}>SPY</Text>
        <Text style={styles.mono}>
          ${data.spy_price?.toFixed(2) ?? "--"}{" "}
          {data.spy_change_20d !== undefined && (
            <Text
              style={{
                color:
                  (data.spy_change_20d ?? 0) >= 0
                    ? colors.bullish
                    : colors.bearish,
              }}
            >
              ({data.spy_change_20d >= 0 ? "+" : ""}
              {data.spy_change_20d?.toFixed(2)}% · 20d)
            </Text>
          )}
        </Text>
      </View>
      {data.recommendation && (
        <View style={styles.row}>
          <Text style={styles.muted}>Recommendation</Text>
          <Text style={[styles.mono, { color: biasColor }]}>
            {data.recommendation.bias} · {data.recommendation.position_size}
          </Text>
        </View>
      )}
    </View>
  );
}

function BreadthCard({
  data,
  loading,
}: {
  data: BreadthResponse | undefined;
  loading: boolean;
}) {
  if (loading) return <CardSkeleton title="BREADTH" />;
  if (!data || !data.total) return null;
  const bullPct = data.bullish_pct;
  const color =
    bullPct >= 60 ? colors.bullish : bullPct <= 40 ? colors.bearish : colors.amber;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>BREADTH</Text>
      <View style={styles.row}>
        <Text style={styles.muted}>Bullish</Text>
        <Text style={[styles.mono, { color }]}>
          {data.bullish}/{data.total} ({bullPct.toFixed(1)}%)
        </Text>
      </View>
      <View style={styles.barTrack}>
        <View
          style={[
            styles.barFill,
            { width: `${bullPct}%`, backgroundColor: color },
          ]}
        />
      </View>
      <View style={[styles.row, { marginTop: 4 }]}>
        <Text style={styles.muted}>Above EMA21</Text>
        <Text style={styles.mono}>
          {data.above_ema21}/{data.total} ({data.above_ema21_pct.toFixed(1)}%)
        </Text>
      </View>
    </View>
  );
}

function SectorCard({
  data,
  loading,
}: {
  data: SectorFlow[] | undefined;
  loading: boolean;
}) {
  if (loading) return <CardSkeleton title="SECTOR FLOW" />;
  if (!data || !data.length) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>SECTOR FLOW</Text>
      {data.slice(0, 8).map((s) => {
        const c =
          s.flow_direction === "inflow"
            ? colors.bullish
            : s.flow_direction === "outflow"
            ? colors.bearish
            : colors.textMuted;
        return (
          <View key={s.sector} style={styles.row}>
            <Text style={styles.mono} numberOfLines={1}>
              {s.sector}
            </Text>
            <View style={{ flexDirection: "row", gap: spacing.md }}>
              <Text style={styles.muted}>mom {s.momentum_count}</Text>
              <Text style={[styles.mono, { color: c }]}>
                {s.flow_direction} {(s.flow_strength * 100).toFixed(0)}%
              </Text>
            </View>
          </View>
        );
      })}
    </View>
  );
}

function SignalsCard({
  data,
  loading,
}: {
  data: SignalSummary[] | undefined;
  loading: boolean;
}) {
  if (loading) return <CardSkeleton title="TOP SIGNALS" />;
  if (!data || !data.length) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>TOP SIGNALS</Text>
      {data.slice(0, 10).map((s, i) => (
        <Link
          key={`${s.symbol}-${i}`}
          href={`/instrument/${s.symbol}`}
          asChild
        >
          <Pressable
            style={({ pressed }) => [
              {
                paddingVertical: 6,
                borderBottomWidth: 1,
                borderBottomColor: colors.borderSubtle,
              },
              pressed && { opacity: 0.6 },
            ]}
          >
            <View style={styles.row}>
              <View style={{ flexDirection: "row", gap: spacing.sm }}>
                <Text
                  style={[
                    styles.mono,
                    {
                      color:
                        s.action === "BUY" ? colors.bullish : colors.bearish,
                      fontWeight: "700",
                    },
                  ]}
                >
                  {s.action}
                </Text>
                <Text style={styles.mono}>{s.symbol}</Text>
              </View>
              <Text style={styles.muted}>
                {(s.confidence * 100).toFixed(0)}% · ${s.entry.toFixed(2)}
              </Text>
            </View>
            <Text style={[styles.muted, { fontSize: 11, marginTop: 2 }]}>
              {s.setup_type.replace(/_/g, " ")}
            </Text>
          </Pressable>
        </Link>
      ))}
    </View>
  );
}

function DarkPoolCard({
  data,
  loading,
}: {
  data: DarkPoolScanRow[] | undefined;
  loading: boolean;
}) {
  if (loading) return null;
  if (!data || !data.length) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>DARK POOL</Text>
      {data.slice(0, 8).map((r, i) => {
        const c =
          r.trend === "accumulating"
            ? colors.bullish
            : r.trend === "distributing"
            ? colors.bearish
            : colors.textMuted;
        return (
          <Link
            key={`${r.symbol}-${i}`}
            href={`/instrument/${r.symbol}`}
            asChild
          >
            <Pressable style={styles.row}>
              <Text style={styles.mono}>{r.symbol}</Text>
              <Text style={[styles.mono, { color: c }]}>
                {r.trend} · {r.recent_short_pct.toFixed(1)}% short
              </Text>
            </Pressable>
          </Link>
        );
      })}
    </View>
  );
}

function OptionsFlowCard({
  data,
  loading,
}: {
  data: OptionsFlowScanRow[] | undefined;
  loading: boolean;
}) {
  if (loading) return null;
  if (!data || !data.length) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>OPTIONS FLOW</Text>
      {data.slice(0, 8).map((r, i) => {
        const c =
          r.flow_sentiment === "bullish"
            ? colors.bullish
            : r.flow_sentiment === "bearish"
            ? colors.bearish
            : colors.textMuted;
        return (
          <Link
            key={`${r.symbol}-${i}`}
            href={`/instrument/${r.symbol}`}
            asChild
          >
            <Pressable style={styles.row}>
              <Text style={styles.mono}>{r.symbol}</Text>
              <Text style={[styles.mono, { color: c }]}>
                {r.flow_sentiment} · p/c {r.put_call_ratio.toFixed(2)}
              </Text>
            </Pressable>
          </Link>
        );
      })}
    </View>
  );
}

function IpoCard({
  upcoming,
  recent,
  loading,
}: {
  upcoming: { symbol: string; company: string; date: string }[];
  recent: { symbol: string; company: string; date: string }[];
  loading: boolean;
}) {
  if (loading) return null;
  if (!upcoming.length && !recent.length) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>IPO CALENDAR</Text>
      {upcoming.length > 0 && (
        <>
          <Text
            style={[styles.muted, { marginTop: 4, fontWeight: "700" }]}
          >
            Upcoming
          </Text>
          {upcoming.slice(0, 4).map((i) => (
            <View key={`u-${i.symbol}`} style={styles.row}>
              <Text style={styles.mono}>{i.symbol}</Text>
              <Text style={styles.muted} numberOfLines={1}>
                {i.date} · {i.company}
              </Text>
            </View>
          ))}
        </>
      )}
      {recent.length > 0 && (
        <>
          <Text
            style={[styles.muted, { marginTop: 8, fontWeight: "700" }]}
          >
            Recent
          </Text>
          {recent.slice(0, 4).map((i) => (
            <View key={`r-${i.symbol}`} style={styles.row}>
              <Text style={styles.mono}>{i.symbol}</Text>
              <Text style={styles.muted} numberOfLines={1}>
                {i.date} · {i.company}
              </Text>
            </View>
          ))}
        </>
      )}
    </View>
  );
}

// Tonight's overnight picks (GET /overnight-picks, src/scanner/overnight_picks.py),
// the same list Telegram gets at 15:25 New York time.
function TonightCard() {
  const q = useQuery({
    queryKey: ["overnight-picks"],
    queryFn: api.overnightPicks,
    staleTime: 10 * 60_000,
    refetchInterval: (query) => (query.state.data?.retry ? 60_000 : false),
  });
  const d = q.data;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>TONIGHT&apos;S PICKS · BUY CLOSE, SELL OPEN</Text>
      {q.isLoading ? (
        <ActivityIndicator color={colors.primary} />
      ) : !d || !d.ok ? (
        <Text style={styles.muted}>{d?.note ?? "Could not load tonight's picks."}</Text>
      ) : (
        <View style={{ gap: 4 }}>
          {d.picks.length === 0 ? (
            <Text style={styles.muted}>No stock clears the bar tonight.</Text>
          ) : (
            d.picks.map((p) => (
              <Link key={p.symbol} href={`/instrument/${p.symbol}`} asChild>
                <Pressable style={({ pressed }) => [{ paddingVertical: 4 }, pressed && { opacity: 0.6 }]}>
                  <View style={styles.row}>
                    <Text style={styles.mono}>{p.symbol}</Text>
                    <Text style={styles.mono}>${p.last_close.toFixed(2)}</Text>
                  </View>
                  <Text style={[styles.muted, { fontSize: 11 }]}>
                    {pickLine(p)} · last {p.recent_sessions}: {p.recent_up} · avg night {signedPct(p.avg_night, 2)}
                    {afterCosts(p.avg_after_costs)}
                    {p.earnings_known === false ? " · earnings date unknown" : ""}
                  </Text>
                </Pressable>
              </Link>
            ))
          )}
          {(d.big ?? []).length > 0 ? (
            <View style={{ gap: 4, marginTop: 4 }}>
              <Text style={[styles.muted, { color: colors.text }]}>
                Biggest average nights, bigger moves both ways
                {d.spy_avg_night != null ? ` (SPY ${signedPct(d.spy_avg_night, 2)})` : ""}
              </Text>
              {(d.big ?? []).map((p) => (
                <Link key={p.symbol} href={`/instrument/${p.symbol}`} asChild>
                  <Pressable style={({ pressed }) => [{ paddingVertical: 4 }, pressed && { opacity: 0.6 }]}>
                    <View style={styles.row}>
                      <Text style={styles.mono}>{p.symbol}</Text>
                      <Text style={styles.mono}>${p.last_close.toFixed(2)}</Text>
                    </View>
                    <Text style={[styles.muted, { fontSize: 11 }]}>
                      {bigPickLine(p)} · last {p.recent_sessions} avg {signedPct(p.recent_avg_night, 2)}
                      {p.earnings_known === false ? " · earnings date unknown" : ""}
                    </Text>
                  </Pressable>
                </Link>
              ))}
              <Text style={[styles.muted, { fontSize: 11, color: colors.textDim }]}>
                {recordLine(d.record_big).replace("Picks so far", "These picks so far")}
              </Text>
            </View>
          ) : null}
          {leftOutLines(d.left_out).map((line) => (
            <Text key={line} style={[styles.muted, { fontSize: 11 }]}>
              {line}
            </Text>
          ))}
          {(d.notes ?? []).map((n) => (
            <Text key={n} style={[styles.muted, { fontSize: 11, color: colors.amber }]}>
              {n}.
            </Text>
          ))}
          <Text style={[styles.muted, { fontSize: 11, color: colors.textDim }]}>
            {recordLine(d.record)}. {costLine(d) ? `${costLine(d)}. ` : ""}
            {d.note ?? ""}
          </Text>
        </View>
      )}
    </View>
  );
}

// Stocks that most often go up overnight (any amount), over the last 100 sessions
// (GET /overnight-screen, src/scanner/gap_stats.py; the web Overnight page has
// the full table).
const OVERNIGHT_SORTS: OvernightSort[] = ["opened_higher", "overnight_avg", "night_minus_day", "up_night_down_day"];
const OVERNIGHT_SESSIONS = 100;

function OvernightCard() {
  const [sort, setSort] = useState<OvernightSort>("opened_higher");
  const q = useQuery({
    queryKey: ["overnight-screen", OVERNIGHT_SESSIONS, sort],
    queryFn: () => api.overnightScreen(OVERNIGHT_SESSIONS, sort, 10),
    staleTime: 30 * 60_000,
    // "busy, try again in a minute" (or a failed load) is asked again a minute later
    refetchInterval: (query) => (query.state.data?.retry ? 60_000 : false),
  });
  const rows = q.data?.ok ? q.data.rows : [];
  const spy = q.data?.ok ? q.data.baseline : null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>UP OVERNIGHT · LAST {OVERNIGHT_SESSIONS} NIGHTS</Text>
      {spy ? (
        <Text style={[styles.muted, { fontSize: 11, marginBottom: 6 }]}>
          Yardstick: SPY went up {upNights(spy)} of nights.
        </Text>
      ) : null}
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
        {OVERNIGHT_SORTS.map((s) => (
          <Pressable
            key={s}
            onPress={() => setSort(s)}
            style={{
              borderWidth: 1,
              borderColor: sort === s ? colors.primary : colors.border,
              borderRadius: radius.sm,
              paddingHorizontal: 8,
              paddingVertical: 3,
            }}
          >
            <Text style={{ color: sort === s ? colors.primary : colors.textMuted, fontSize: 11 }}>
              {SORT_LABEL[s]}
            </Text>
          </Pressable>
        ))}
      </View>
      {q.isLoading ? (
        <ActivityIndicator color={colors.primary} />
      ) : rows.length === 0 ? (
        <Text style={styles.muted}>{q.data?.note ?? "Could not load the screen."}</Text>
      ) : (
        rows.map((r) => (
          <Link key={r.symbol} href={`/instrument/${r.symbol}`} asChild>
            <Pressable
              style={({ pressed }) => [
                { paddingVertical: 7, borderBottomWidth: 1, borderBottomColor: colors.borderSubtle },
                pressed && { opacity: 0.6 },
              ]}
            >
              <View style={styles.row}>
                <Text style={styles.mono}>{r.symbol}</Text>
                <Text style={styles.mono}>up {upNights(r)}</Text>
              </View>
              <Text style={[styles.muted, { fontSize: 11, marginTop: 2 }]}>
                {sort === "overnight_avg" ? `${avgTypical(r)} · ` : ""}
                {nightSizes(r)} · overnight {signedPct(r.overnight_total)} vs day {signedPct(r.day_total)} · up
                then down {r.up_night_down_day}x
              </Text>
            </Pressable>
          </Link>
        ))
      )}
    </View>
  );
}

// Stocks with the most days that closed 5% or more from the prior close, last
// 20 sessions (about a month). The web 5% Movers page has the full table.
const BIG_SORTS: OvernightSort[] = ["big_days", "big_up", "big_down"];

function BigMoversCard() {
  const [sort, setSort] = useState<OvernightSort>("big_days");
  const q = useQuery({
    queryKey: ["overnight-screen", 20, sort],
    queryFn: () => api.overnightScreen(20, sort, 10),
    staleTime: 30 * 60_000,
    refetchInterval: (query) => (query.state.data?.retry ? 60_000 : false),
  });
  const rows = q.data?.ok ? q.data.rows : [];
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>5% MOVERS · LAST MONTH</Text>
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
        {BIG_SORTS.map((s) => (
          <Pressable
            key={s}
            onPress={() => setSort(s)}
            style={{
              borderWidth: 1,
              borderColor: sort === s ? colors.primary : colors.border,
              borderRadius: radius.sm,
              paddingHorizontal: 8,
              paddingVertical: 3,
            }}
          >
            <Text style={{ color: sort === s ? colors.primary : colors.textMuted, fontSize: 11 }}>
              {SORT_LABEL[s]}
            </Text>
          </Pressable>
        ))}
      </View>
      {q.isLoading ? (
        <ActivityIndicator color={colors.primary} />
      ) : rows.length === 0 ? (
        <Text style={styles.muted}>{q.data?.note ?? "Could not load the screen."}</Text>
      ) : (
        rows.map((r) => (
          <Link key={r.symbol} href={`/instrument/${r.symbol}`} asChild>
            <Pressable
              style={({ pressed }) => [
                { paddingVertical: 7, borderBottomWidth: 1, borderBottomColor: colors.borderSubtle },
                pressed && { opacity: 0.6 },
              ]}
            >
              <View style={styles.row}>
                <Text style={styles.mono}>{r.symbol}</Text>
                <Text style={styles.mono}>{bigDays(r)}</Text>
              </View>
              <Text style={[styles.muted, { fontSize: 11, marginTop: 2 }]}>{bigDetail(r)}</Text>
            </Pressable>
          </Link>
        ))
      )}
    </View>
  );
}

// The open estimate (GET /btc-open), one card for each of its sections: the
// crypto stocks from their coin's and the chip stocks' moves since the last
// close, the space stocks from the market's. Both cards share one request.
const BTC_OPEN_ROWS = 8;

function BtcOpenCard({ group }: { group: OpenGroup }) {
  const [all, setAll] = useState(false);
  const q = useQuery({
    queryKey: ["btc-open"],
    queryFn: api.btcOpen,
    staleTime: 60_000,
    // keeps asking in the session too: the tab stays mounted and focus does not refetch
    refetchInterval: (query) => btcPollMs(query.state.data),
  });
  const d = q.data?.ok ? q.data : null;
  const space = group === "space";
  const stocks = d ? groupStocks(d.stocks, group) : [];
  // the space card only once there are space stocks to show (the crypto card says what went wrong)
  if (space && stocks.length === 0) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>{space ? "SPACE STOCKS: ESTIMATED OPEN" : "CRYPTO POINTS TO THE OPEN"}</Text>
      {q.isLoading ? (
        <ActivityIndicator color={colors.primary} />
      ) : !d ? (
        <Text style={styles.muted}>{q.data?.note ?? "Could not load the estimate."}</Text>
      ) : (
        <>
          <Text style={[styles.muted, { fontSize: 11, marginBottom: 4 }]}>{space ? marketHeadline(d) : btcHeadline(d)}</Text>
          {(all ? stocks : stocks.slice(0, BTC_OPEN_ROWS)).map((s) => (
            <Link key={s.symbol} href={`/instrument/${s.symbol}`} asChild>
              <Pressable
                style={({ pressed }) => [
                  { paddingVertical: 6, borderBottomWidth: 1, borderBottomColor: colors.borderSubtle },
                  pressed && { opacity: 0.6 },
                ]}
              >
                <View style={styles.row}>
                  <Text style={styles.mono}>{s.symbol}</Text>
                  <Text style={[styles.muted, { fontSize: 11 }]}>{btcStockLine(s)}</Text>
                </View>
                <Text style={[styles.muted, { fontSize: 11, marginTop: 2 }]}>{btcRecordLine(s)}</Text>
              </Pressable>
            </Link>
          ))}
          {stocks.length > BTC_OPEN_ROWS ? (
            <Pressable onPress={() => setAll(!all)} style={{ paddingTop: 6 }}>
              <Text style={[styles.muted, { fontSize: 11 }]}>
                {all ? "Show fewer" : `Show all ${stocks.length}`}
              </Text>
            </Pressable>
          ) : null}
        </>
      )}
    </View>
  );
}

const MARKET_SORTS: WholeMarketSort[] = ["typical", "t", "recent"];

// The weekly whole-market scan (GET /whole-market): every liquid US stock
// whose nights held up over 100 and the last 20, after costs.
function WholeMarketCard() {
  const [sort, setSort] = useState<WholeMarketSort>("typical");
  const q = useQuery({
    queryKey: ["whole-market", sort],
    queryFn: () => api.wholeMarket(sort, 15),
    staleTime: 30 * 60_000,
    // the first build takes a minute or two: ask again until it is there
    refetchInterval: (query) => (query.state.data?.retry ? 60_000 : false),
  });
  const d = q.data?.ok ? q.data : null;
  const chance = chanceLine(d?.summary);
  const luck = d?.summary && (d.summary.t2 ?? 0) <= (d.summary.chance_t2 ?? 0);
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>WHOLE MARKET · WEEKLY</Text>
      {d ? (
        <>
          <Text style={[styles.muted, { fontSize: 11 }]}>{marketSummary(d)}</Text>
          {chance ? (
            <Text style={[styles.muted, { fontSize: 11, marginBottom: 6, color: luck ? colors.amber : colors.textMuted }]}>
              {chance}.
            </Text>
          ) : null}
        </>
      ) : null}
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
        {MARKET_SORTS.map((s) => (
          <Pressable
            key={s}
            onPress={() => setSort(s)}
            style={{
              borderWidth: 1,
              borderColor: sort === s ? colors.primary : colors.border,
              borderRadius: radius.sm,
              paddingHorizontal: 8,
              paddingVertical: 3,
            }}
          >
            <Text style={{ color: sort === s ? colors.primary : colors.textMuted, fontSize: 11 }}>
              {MARKET_SORT_LABEL[s]}
            </Text>
          </Pressable>
        ))}
      </View>
      {q.isLoading ? (
        <ActivityIndicator color={colors.primary} />
      ) : !d ? (
        <Text style={styles.muted}>{q.data?.note ?? "Could not load the whole-market scan."}</Text>
      ) : (
        d.rows.map((r) => (
          <Link key={r.symbol} href={`/instrument/${r.symbol}`} asChild>
            <Pressable
              style={({ pressed }) => [
                { paddingVertical: 7, borderBottomWidth: 1, borderBottomColor: colors.borderSubtle },
                pressed && { opacity: 0.6 },
              ]}
            >
              <View style={styles.row}>
                <Text style={styles.mono}>{r.symbol}</Text>
                <Text style={styles.mono}>${r.price.toFixed(2)}</Text>
              </View>
              <Text style={[styles.muted, { fontSize: 11 }]} numberOfLines={1}>
                {r.name}
              </Text>
              <Text style={[styles.muted, { fontSize: 11, marginTop: 2 }]}>{marketLine(r)}</Text>
              <Text style={[styles.muted, { fontSize: 11 }]}>{marketReturns(r)}</Text>
              {marketFlags(r) ? (
                <Text style={[styles.muted, { fontSize: 11, color: colors.amber }]}>{marketFlags(r)}</Text>
              ) : null}
            </Pressable>
          </Link>
        ))
      )}
    </View>
  );
}

function CardSkeleton({ title }: { title: string }) {
  return (
    <View style={styles.card}>
      <Text style={styles.cardTitle}>{title}</Text>
      <ActivityIndicator color={colors.primary} />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: colors.bg },
  header: {
    paddingHorizontal: spacing.lg,
    paddingTop: spacing.sm,
    paddingBottom: spacing.md,
  },
  title: { color: colors.text, fontSize: 22, fontWeight: "700" },
  subtitle: { color: colors.textDim, fontSize: 12, marginTop: 2 },
  scrollContent: {
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.xxl,
    gap: spacing.md,
  },
  card: {
    backgroundColor: colors.bgElevated,
    borderRadius: radius.md,
    padding: spacing.md,
    borderWidth: 1,
    borderColor: colors.borderSubtle,
  },
  cardTitle: {
    color: colors.textDim,
    fontSize: 10,
    fontWeight: "700",
    letterSpacing: 0.5,
    marginBottom: spacing.sm,
  },
  big: {
    color: colors.primary,
    fontSize: 22,
    fontWeight: "800",
    textTransform: "capitalize",
  },
  row: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    paddingVertical: 4,
  },
  muted: { color: colors.textMuted, fontSize: 12 },
  mono: {
    color: colors.text,
    fontSize: 13,
    fontVariant: ["tabular-nums"],
  },
  barTrack: {
    height: 5,
    backgroundColor: colors.bgCard,
    borderRadius: 3,
    marginTop: 4,
  },
  barFill: { height: 5, borderRadius: 3 },
});
