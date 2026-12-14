import { useState, useEffect } from "react";
import { supabase } from "@/lib/supabase";
import { ALL_HORIZONS, daysToLabelFromBase } from "@/lib/constants";
import { PriceRow, LatestRow, MultiForecastRow, ProcessedForecast, ModelInfo } from "@/lib/types";

export function useCryptoData(symbol: string) {
  const [symbols, setSymbols] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<{
    symbol: string;
    series: PriceRow[];
    latestInsight: LatestRow | null;
    forecasts: ProcessedForecast[];
    currentPrice: number | null;
    modelInfo: ModelInfo | null;
  } | null>(null);

  // Mirrors pipeline/model.py (FEATURE_COLUMNS) and the selection rule in generate_insight.py.
  const getModelInfo = (method: string): ModelInfo => {
    switch (method) {
      case 'xgboost':
        return {
          method: 'XGBoost',
          description: 'Gradient-boosted trees predicting the next-day log return from 30 days of price-derived features; served only when it beat the naive baseline on the 1-day holdout.',
          features: ['Daily log returns (last 14 days)', 'Mean and volatility of returns (7, 14, 30 days)', 'Close / moving average (5, 10, 20 days)', 'Position in 5-day range'],
        };
      case 'naive':
        return {
          method: 'Naive (latest close)',
          description: 'Repeats the latest close. Served when XGBoost did not beat it on the 1-day holdout.',
          features: ['Latest close'],
        };
      default:
        return {
          method: 'Unknown',
          description: 'Model information not available.',
          features: [],
        };
    }
  };

  useEffect(() => {
    // Same list as pipeline/symbols.txt; used if the symbols view can't be read.
    const fallbackSymbols = [
      "BTC-USD", "ETH-USD", "XRP-USD", "LTC-USD", "BCH-USD", "LINK-USD",
      "ADA-USD", "XLM-USD", "SOL-USD", "DOT-USD", "DOGE-USD", "AVAX-USD",
      "TRX-USD", "ALGO-USD", "ICP-USD", "NEAR-USD", "HBAR-USD", "UNI-USD",
      "AAVE-USD", "INJ-USD", "GRT-USD", "POL-USD",
    ];
    const fetchSymbols = async () => {
      try {
        // Tables are RLS-protected; the dashboard reads only views.
        const { data, error } = await supabase
          .from("symbols")
          .select("symbol")
          .order("symbol");
        if (error || !data || data.length === 0) {
          if (error) console.error("Failed to fetch symbols:", error);
          setSymbols(fallbackSymbols);
          return;
        }
        setSymbols(data.map(d => d.symbol));
      } catch (e) {
        console.error("Connection error:", e);
        setSymbols(fallbackSymbols);
      }
    };
    fetchSymbols();
  }, []);

  useEffect(() => {
    if (!symbol) return;

    const fetchDataForSymbol = async () => {
      setLoading(true);
      setError(null);

      try {
        const [{ data: prices }, { data: latestRows }, { data: mfRows }] = await Promise.all([
          supabase.from("price_last_120d").select("symbol, ds, close, ma_7").eq("symbol", symbol).order("ds", { ascending: true }),
          supabase.from("latest_forecast_insight").select("*").eq("symbol", symbol).limit(1),
          supabase.from("latest_forecasts_all").select("*").eq("symbol", symbol).order("ds", { ascending: true }),
        ]);

        const series = (prices || []) as PriceRow[];
        const latestInsight = (latestRows && latestRows[0]) as LatestRow | null;
        const multiForecasts = (mfRows || []) as MultiForecastRow[];

        const currentPrice = series.length > 0 ? series[series.length - 1].close : null;
        
        const forecastMap: Record<string, MultiForecastRow> = {};
        if (latestInsight) {
          for (const r of multiForecasts) {
            const label = daysToLabelFromBase(latestInsight.forecast_for_day, r.ds);
            forecastMap[label] = r;
          }
        }

        const processedForecasts = ALL_HORIZONS.map(label => {
          const forecast = forecastMap[label];
          if (!forecast || currentPrice === null) {
            return { label, date: "—", forecastPrice: null, change: null, percentChange: null };
          }
          const change = forecast.forecast_close - currentPrice;
          const percentChange = (change / currentPrice);
          return {
            label,
            date: forecast.ds,
            forecastPrice: forecast.forecast_close,
            change,
            percentChange,
          };
        });

        const forecastMethod = multiForecasts.length > 0 ? multiForecasts[0].forecast_method : 'unknown';
        const modelInfo = getModelInfo(forecastMethod);

        setData({
          symbol,
          series,
          latestInsight,
          forecasts: processedForecasts,
          currentPrice,
          modelInfo,
        });

      } catch (e: unknown) {
        const errorMessage = e instanceof Error ? e.message : "An unexpected error occurred.";
        setError(errorMessage);
      } finally {
        setLoading(false);
      }
    };

    fetchDataForSymbol();
  }, [symbol]);

  return { data, loading, error, symbols };
}