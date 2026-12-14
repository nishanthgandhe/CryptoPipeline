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

  const getModelInfo = (method: string, symbol: string): ModelInfo => {
    switch (method) {
      case 'xgboost': {
        // Feature lists mirror prepare_multivariate_data / prepare_price_only_data
        // in pipeline/generate_insight.py. Only BTC-USD has volume/supply data.
        const isBTC = symbol === 'BTC-USD';
        return {
          method: 'XGBoost',
          description: isBTC
            ? 'Gradient-boosted trees on a 14-day window of price, trade volume and supply features (BTC only).'
            : 'Gradient-boosted trees on a 14-day window of price-derived features.',
          features: isBTC
            ? ['Close', 'Trade volume', 'Total supply', 'Daily % change', 'Momentum (3d, 7d)', '7d volatility', 'Price / 7d SMA', 'Volume % change']
            : ['Close', '% change (1d, 2d)', 'Momentum (3d, 7d, 14d)', 'Price / SMA (5, 10, 20)', 'SMA5 / SMA20', 'Volatility (5d, 10d)', 'Volatility ratio (5d/10d)', '5d range position'],
        };
      }
      case 'holtwinters':
        return {
          method: 'Holt-Winters',
          description: 'Exponential smoothing with additive trend and 7-day seasonality (trend-only if that fit fails), using fixed smoothing parameters.',
          features: ['Close'],
        };
      case 'naive':
        return {
          method: 'Naive (last price)',
          description: 'Repeats the last close in its input series for every horizon.',
          features: ['Close'],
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
    const fetchSymbols = async () => {
      try {
        console.log("Fetching symbols...");
        const { data, error } = await supabase
          .from("insights")
          .select("symbol")
          .order("symbol");
        
        if (error) {
          console.error("Failed to fetch symbols:", error);
          const fallbackSymbols = [
            "BTC-USD", "ETH-USD", "XRP-USD", "LTC-USD", "BCH-USD", "LINK-USD",
            "ADA-USD", "XLM-USD", "SOL-USD", "DOT-USD", "DOGE-USD", "AVAX-USD",
            "ALGO-USD", "ICP-USD", "NEAR-USD", "HBAR-USD", "UNI-USD", "AAVE-USD",
            "MKR-USD", "SNX-USD", "INJ-USD", "GRT-USD"
          ];
          console.log("Using fallback symbols:", fallbackSymbols);
          setSymbols(fallbackSymbols);
          return;
        }
        
        const uniqueSymbols = [...new Set(data?.map(d => d.symbol) || [])];
        console.log("Fetched symbols from DB:", uniqueSymbols);
        setSymbols(uniqueSymbols);
      } catch (e) {
        console.error("Connection error:", e);
        const fallbackSymbols = [
          "BTC-USD", "ETH-USD", "XRP-USD", "LTC-USD", "BCH-USD", "LINK-USD",
          "ADA-USD", "XLM-USD", "SOL-USD", "DOT-USD", "DOGE-USD", "AVAX-USD",
          "ALGO-USD", "ICP-USD", "NEAR-USD", "HBAR-USD", "UNI-USD", "AAVE-USD",
          "MKR-USD", "SNX-USD", "INJ-USD", "GRT-USD"
        ];
        console.log("Using fallback symbols due to error:", fallbackSymbols);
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
        const modelInfo = getModelInfo(forecastMethod, symbol);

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