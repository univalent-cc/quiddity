defmodule Quiddity.Identity.Text do
  @moduledoc false
  # The conversions of spec 5.5: values written as text, read as the kind
  # declares. Each function returns {:ok, value} or {:error, message}.

  import Bitwise

  @min_int -Integer.pow(2, 63)
  @max_int Integer.pow(2, 64) - 1

  # Spec 5.5 removes ASCII whitespace only, from both ends.
  def trim(s), do: Regex.replace(~r/\A[ \t\n\r]+|[ \t\n\r]+\z/, s, "")

  @bools %{
    "true" => true,
    "t" => true,
    "yes" => true,
    "y" => true,
    "on" => true,
    "1" => true,
    "false" => false,
    "f" => false,
    "no" => false,
    "n" => false,
    "off" => false,
    "0" => false
  }

  def bool(s) do
    case Map.fetch(@bools, s |> trim() |> String.downcase()) do
      {:ok, b} -> {:ok, b}
      :error -> {:error, "not a boolean: #{inspect(s)}"}
    end
  end

  @decimal ~r/\A([+-]?)(0|[1-9][0-9]*)(?:\.([0-9]+))?(?:[eE]([+-]?[0-9]+))?\z/

  @doc "Decimal text as an exact {mantissa, exponent}: mantissa × 10^exponent."
  def decimal(text) do
    case Regex.run(@decimal, text, capture: :all_but_first) do
      nil ->
        nil

      [sign, int | rest] ->
        frac = Enum.at(rest, 0, "")
        exp = Enum.at(rest, 1, "")
        exp = if exp == "", do: 0, else: String.to_integer(exp)
        m = String.to_integer(int <> frac)
        m = if sign == "-", do: -m, else: m
        {m, exp - byte_size(frac)}
    end
  end

  @doc "The value spec 2.7 gives decimal text as a JSON number."
  def json_number(text) do
    body = String.trim_leading(text, "+")

    with true <- Regex.match?(~r/\A-?(0|[1-9][0-9]*)\z/, body),
         n = String.to_integer(body),
         true <- n >= @min_int and n <= @max_int do
      n
    else
      _ ->
        {m, e} = decimal(text)
        to_float(m, e)
    end
  end

  @doc "The binary64 value nearest to m × 10^e, normalized."
  def to_float(0, _e), do: 0

  def to_float(m, e) do
    Quiddity.Value.normalize(:erlang.binary_to_float("#{m}.0e#{e}"))
  rescue
    # binary_to_float rounds an underflow to zero itself and raises only on
    # overflow, which a negative exponent does not rule out: m may have
    # more digits than e takes away.
    ArgumentError -> if m > 0, do: {:float, :infinity}, else: {:float, :neg_infinity}
  end

  @number_tokens %{
    "nan" => :nan,
    "+nan" => :nan,
    "-nan" => :nan,
    "inf" => :infinity,
    "+inf" => :infinity,
    "infinity" => :infinity,
    "+infinity" => :infinity,
    "∞" => :infinity,
    "+∞" => :infinity,
    "-inf" => :neg_infinity,
    "-infinity" => :neg_infinity,
    "-∞" => :neg_infinity
  }

  def number(s) do
    text = trim(s)

    token =
      case String.downcase(text) do
        # A minus sign, U+2212, stands for "-" in the negative infinities only.
        "−" <> rest when rest in ["inf", "infinity", "∞"] -> "-" <> rest
        token -> token
      end

    cond do
      Map.has_key?(@number_tokens, token) -> {:ok, {:float, @number_tokens[token]}}
      decimal(text) != nil -> {:ok, json_number(text)}
      true -> {:error, "not a number: #{inspect(s)}"}
    end
  end

  def integer(s) do
    case decimal(trim(s)) do
      {m, e} when e >= 0 ->
        {:ok, m * Integer.pow(10, e)}

      {m, e} ->
        d = Integer.pow(10, -e)
        if rem(m, d) == 0, do: {:ok, div(m, d)}, else: {:error, "not an integer: #{inspect(s)}"}

      nil ->
        {:error, "not an integer: #{inspect(s)}"}
    end
  end

  @uuid ~r/\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z/
  @uuid_simple ~r/\A[0-9a-f]{32}\z/

  def uuid(s) do
    with text when is_binary(text) <- s |> trim() |> String.downcase() |> unwrap_uuid(),
         text = hyphenate(text),
         true <- Regex.match?(@uuid, text) do
      {:ok, text}
    else
      _ -> {:error, "not a UUID: #{inspect(s)}"}
    end
  end

  # A UUID in braces, or a URN (whose UUID is hyphenated).
  defp unwrap_uuid("urn:uuid:" <> rest),
    do: if(Regex.match?(@uuid, rest), do: rest, else: :invalid)

  defp unwrap_uuid(text) do
    if String.starts_with?(text, "{") and String.ends_with?(text, "}"),
      do: String.slice(text, 1..-2//1),
      else: text
  end

  # A UUID's 32 digits, hyphenated.
  defp hyphenate(text) do
    if Regex.match?(@uuid_simple, text) do
      <<a::binary-8, b::binary-4, c::binary-4, d::binary-4, e::binary-12>> = text
      Enum.join([a, b, c, d, e], "-")
    else
      text
    end
  end

  def hex(s) do
    text = trim(s)

    if Regex.match?(~r/\A(?:[0-9a-fA-F]{2})*\z/, text),
      do: {:ok, Base.decode16!(text, case: :mixed)},
      else: {:error, "not hex: #{inspect(s)}"}
  end

  def base64(s) do
    text = trim(s)
    body = String.trim_trailing(text, "=")

    with nil <- base64_problem(text, body),
         {:ok, bytes} <-
           body
           |> String.replace("-", "+")
           |> String.replace("_", "/")
           |> Base.decode64(padding: false) do
      {:ok, bytes}
    else
      :error -> {:error, "not base64: #{inspect(s)}"}
      problem -> {:error, problem}
    end
  end

  # What is wrong with base64 text, before its body is decoded, or nil.
  defp base64_problem(text, body) do
    padding = byte_size(text) - byte_size(body)

    cond do
      String.contains?(body, ["+", "/"]) and String.contains?(body, ["-", "_"]) ->
        "base64 mixes the standard and URL-safe alphabets"

      padding > 0 and (rem(byte_size(text), 4) != 0 or padding > 2) ->
        "incorrect base64 padding"

      rem(byte_size(body), 4) == 1 ->
        "not base64"

      true ->
        nil
    end
  end

  @rfc3339 ~r/\A(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(?:([Zz])|([+-])(\d{2})(?::?(\d{2}))?)?\z/

  def instant(text) do
    case Regex.run(@rfc3339, text) do
      nil ->
        {:error, "not an RFC 3339 date-time: #{inspect(text)}"}

      [_ | groups] ->
        groups = groups ++ List.duplicate("", 11 - length(groups))
        [y, mo, d, h, mi, s, frac, _z, sign, oh, om] = groups
        date_time = Enum.map([y, mo, d, h, mi, s], &String.to_integer/1)

        with :ok <- check_date_time(text, date_time),
             {:ok, offset} <- offset(text, sign, oh, om) do
          [y, mo, d, h, mi, s] = date_time
          secs = days_from_civil(y, mo, d) * 86_400 + h * 3600 + mi * 60 + s - offset
          {:ok, secs * 1_000_000_000 + frac_nanos(frac)}
        end
    end
  end

  # A second of 60 is a leap second, counted as the next minute's first
  # (spec 2.6).
  defp check_date_time(text, [y, mo, d, h, mi, s]) do
    if mo in 1..12 and d >= 1 and d <= days_in_month(y, mo) and h <= 23 and mi <= 59 and s <= 60,
      do: :ok,
      else: {:error, "date or time out of range: #{inspect(text)}"}
  end

  # A UTC offset in seconds; none is UTC.
  defp offset(_text, "", _oh, _om), do: {:ok, 0}

  defp offset(text, sign, oh, om) do
    {oh, om} = {String.to_integer(oh), count(om)}
    sign = if sign == "-", do: -1, else: 1

    if oh > 23 or om > 59,
      do: {:error, "offset out of range: #{inspect(text)}"},
      else: {:ok, (oh * 3600 + om * 60) * sign}
  end

  @duration ~r/\A([+-])?[Pp](?:(\d+)[Ww])?(?:(\d+)[Dd])?(?:[Tt](?:(\d+)[Hh])?(?:(\d+)[Mm])?(?:(\d+)(?:\.(\d{1,9}))?[Ss])?)?\z/

  def duration(text) do
    with [_ | groups] <- Regex.run(@duration, text),
         [sign, w, d, h, mi, s, frac] = groups ++ List.duplicate("", 7 - length(groups)),
         false <- Enum.all?([w, d, h, mi, s], &(&1 == "")) or String.ends_with?(text, ["T", "t"]) do
      [w, d, h, mi, s] = Enum.map([w, d, h, mi, s], &count/1)
      secs = (w * 7 + d) * 86_400 + h * 3600 + mi * 60 + s
      ns = secs * 1_000_000_000 + frac_nanos(frac)
      {:ok, if(sign == "-", do: -ns, else: ns)}
    else
      _ -> bad_duration(text)
    end
  end

  # A count of units, none if it is not written.
  defp count(""), do: 0
  defp count(digits), do: String.to_integer(digits)

  defp bad_duration(text),
    do: {:error, "not an ISO 8601 duration without years or months: #{inspect(text)}"}

  defp frac_nanos(""), do: 0
  defp frac_nanos(frac), do: String.to_integer(String.pad_trailing(frac, 9, "0"))

  defp days_from_civil(y, m, d) do
    y = if m <= 2, do: y - 1, else: y
    era = Integer.floor_div(y, 400)
    yoe = y - era * 400
    doy = div(153 * (m + if(m > 2, do: -3, else: 9)) + 2, 5) + d - 1
    doe = yoe * 365 + div(yoe, 4) - div(yoe, 100) + doy
    era * 146_097 + doe - 719_468
  end

  defp days_in_month(y, 2),
    do: if((rem(y, 4) == 0 and rem(y, 100) != 0) or rem(y, 400) == 0, do: 29, else: 28)

  defp days_in_month(_y, m) when m in [4, 6, 9, 11], do: 30
  defp days_in_month(_y, _m), do: 31

  @doc "UTF-16 code units as WTF-8 bytes (spec 2.3): pairs combined, lone surrogates kept."
  def wtf8(units), do: units |> combine() |> Enum.map(&code_point/1) |> IO.iodata_to_binary()

  defp combine([hi, lo | rest]) when hi in 0xD800..0xDBFF and lo in 0xDC00..0xDFFF,
    do: [0x10000 + ((hi - 0xD800) <<< 10) + (lo - 0xDC00) | combine(rest)]

  defp combine([u | rest]), do: [u | combine(rest)]
  defp combine([]), do: []

  # UTF-8's scheme for any code point, surrogates included.
  def code_point(c) when c < 0x80, do: <<c>>
  def code_point(c) when c < 0x800, do: <<0xC0 ||| c >>> 6, 0x80 ||| (c &&& 0x3F)>>

  def code_point(c) when c < 0x10000,
    do: <<0xE0 ||| c >>> 12, 0x80 ||| (c >>> 6 &&& 0x3F), 0x80 ||| (c &&& 0x3F)>>

  def code_point(c),
    do:
      <<0xF0 ||| c >>> 18, 0x80 ||| (c >>> 12 &&& 0x3F), 0x80 ||| (c >>> 6 &&& 0x3F),
        0x80 ||| (c &&& 0x3F)>>
end
