defmodule Quiddity.Explain do
  @moduledoc false
  # An encoding (spec 3) read back and shown as text, for Quiddity.explain/2.
  #
  # The encoding is what a digest hashes, so showing it shows exactly what
  # counted: fields left out are absent, renamed keys have their new names,
  # quantized values are rounded, and the entries of maps and members of
  # sets are in canonical order. A container's child whose encoding is
  # longer than 32 bytes is written as its digest (spec 3.6): it is shown
  # with that digest, and, if its own encoding is given, its contents. An
  # encoding is read from its last byte backwards, as spec 3.1 makes
  # possible. The text is the same as the Python and TypeScript packages'
  # for the same encoding.

  @t_null 0x01
  @t_false 0x02
  @t_true 0x03
  @t_int 0x10
  @t_float 0x11
  @t_string 0x20
  @t_digest 0x22
  @t_list 0x30
  @t_set 0x31
  @t_map 0x32

  @indent "  "

  # The value whose encoding ends at byte `stop` of `e`, and where that
  # encoding starts. A value is a tuple: its kind, then its contents. A child
  # written as its digest is {:digest, digest}, or, if `children` has its
  # encoding, {:digest, digest, value}.
  def parse(e, stop \\ nil, children \\ %{}) do
    stop = stop || byte_size(e)
    value(:binary.at(e, stop - 1), e, stop, children)
  end

  # The value of tag `t`, at the end of an encoding that ends at `stop`.
  defp value(@t_null, _e, stop, _children), do: {{:null}, stop - 1}

  defp value(t, _e, stop, _children) when t in [@t_false, @t_true],
    do: {{:bool, t == @t_true}, stop - 1}

  defp value(@t_int, e, stop, _children) do
    n = u64(e, stop - 1)
    start = stop - 9 - n
    body = binary_part(e, start, n)
    {{:int, if(n == 0, do: 0, else: signed(body))}, start}
  end

  defp value(@t_float, e, stop, _children) do
    start = stop - 9
    {{:float, float(binary_part(e, start, 8))}, start}
  end

  defp value(@t_string, e, stop, _children) do
    n = u64(e, stop - 1)
    start = stop - 9 - n
    {{:string, binary_part(e, start, n)}, start}
  end

  defp value(@t_digest, e, stop, children) do
    start = stop - 33
    d = binary_part(e, start, 32)

    case children do
      %{^d => encoding} -> {{:digest, d, whole(encoding, children)}, start}
      _ -> {{:digest, d}, start}
    end
  end

  defp value(t, e, stop, children) when t in [@t_list, @t_set, @t_map] do
    count = u64(e, stop - 1)
    n = if t == @t_map, do: count * 2, else: count

    {items, start} =
      Enum.reduce(1..n//1, {[], stop - 9}, fn _, {items, pos} ->
        {item, start} = parse(e, pos, children)
        {[item | items], start}
      end)

    {container(t, items), start}
  end

  defp value(t, _e, stop, _children),
    do: raise(ArgumentError, "not an encoding: tag 0x#{hex(<<t>>)} at byte #{stop - 1}")

  defp container(@t_map, items),
    do: {:map, items |> Enum.chunk_every(2) |> Enum.map(&List.to_tuple/1)}

  defp container(@t_list, items), do: {:list, items}
  defp container(@t_set, items), do: {:set, items}

  # The one value that `e` encodes.
  defp whole(e, children) do
    case parse(e, nil, children) do
      {v, 0} -> v
      {_, start} -> raise ArgumentError, "not one encoding: #{start} bytes before it"
    end
  end

  defp u64(e, stop) do
    <<n::64>> = binary_part(e, stop - 8, 8)
    n
  end

  defp signed(body) do
    size = bit_size(body)
    <<n::signed-big-size(^size)>> = body
    n
  end

  defp float(<<0::1, 0x7FF::11, 0::52>>), do: :infinity
  defp float(<<1::1, 0x7FF::11, 0::52>>), do: :neg_infinity
  defp float(<<_::1, 0x7FF::11, _::52>>), do: :nan
  defp float(<<x::float-big-64>>), do: x

  defp hex(b), do: Base.encode16(b, case: :lower)

  defp count(n, one, many), do: "#{n} #{if n == 1, do: one, else: many}"

  # A float as Python's repr writes it: the shortest decimal that reads
  # back as it, in exponent form below 1e-4 and from 1e16.
  defp float_text(:nan), do: "nan"
  defp float_text(:infinity), do: "inf"
  defp float_text(:neg_infinity), do: "-inf"

  defp float_text(x) do
    {sign, text} =
      case :erlang.float_to_binary(x, [:short]) do
        "-" <> rest -> {"-", rest}
        text -> {"", text}
      end

    {mantissa, exp} =
      case String.split(text, "e") do
        [m, e] -> {m, String.to_integer(e)}
        [m] -> {m, 0}
      end

    {int, frac} =
      case String.split(mantissa, ".") do
        [i, f] -> {i, f}
        [i] -> {i, ""}
      end

    # The significant digits, and the exponent of the first of them.
    all = int <> frac
    lead = byte_size(all) - byte_size(String.trim_leading(all, "0"))
    digits = all |> String.trim_leading("0") |> String.trim_trailing("0")
    digits = if digits == "", do: "0", else: digits
    e = byte_size(int) + exp - lead - 1
    sign <> positioned(digits, e)
  end

  defp positioned(digits, e) when e >= 0 and e < 16 do
    whole = digits |> String.slice(0, e + 1) |> String.pad_trailing(e + 1, "0")

    case String.slice(digits, (e + 1)..-1//1) do
      "" -> whole <> ".0"
      frac -> whole <> "." <> frac
    end
  end

  defp positioned(digits, e) when e >= -4 and e < 0,
    do: "0." <> String.duplicate("0", -e - 1) <> digits

  defp positioned(digits, e) do
    <<first::binary-1, rest::binary>> = digits
    m = if rest == "", do: first, else: first <> "." <> rest
    sign = if e < 0, do: "-", else: "+"
    m <> "e" <> sign <> String.pad_leading(Integer.to_string(abs(e)), 2, "0")
  end

  # A string's bytes: its text, quoted as JSON writes it, if they are UTF-8
  # with lone surrogates allowed (WTF-8, spec 2.3), the surrogates escaped;
  # otherwise their number and hex.
  defp text(b) do
    case code_points(b, []) do
      :error -> "#{count(byte_size(b), "byte", "bytes")} #{hex(b)}"
      cps -> ["\"", Enum.map(cps, &escape/1), "\""] |> IO.iodata_to_binary()
    end
  end

  defp code_points(<<>>, acc), do: Enum.reverse(acc)
  defp code_points(<<c, rest::binary>>, acc) when c < 0x80, do: code_points(rest, [c | acc])

  defp code_points(<<0b110::3, a::5, 0b10::2, b::6, rest::binary>>, acc)
       when a >= 2,
       do: code_points(rest, [a * 64 + b | acc])

  defp code_points(<<0b1110::4, a::4, 0b10::2, b::6, 0b10::2, c::6, rest::binary>>, acc) do
    cp = (a * 64 + b) * 64 + c
    if cp < 0x800, do: :error, else: code_points(rest, [cp | acc])
  end

  defp code_points(
         <<0b11110::5, a::3, 0b10::2, b::6, 0b10::2, c::6, 0b10::2, d::6, rest::binary>>,
         acc
       ) do
    cp = ((a * 64 + b) * 64 + c) * 64 + d
    if cp < 0x10000 or cp > 0x10FFFF, do: :error, else: code_points(rest, [cp | acc])
  end

  defp code_points(_, _), do: :error

  defp escape(?"), do: "\\\""
  defp escape(?\\), do: "\\\\"
  defp escape(?\b), do: "\\b"
  defp escape(?\f), do: "\\f"
  defp escape(?\n), do: "\\n"
  defp escape(?\r), do: "\\r"
  defp escape(?\t), do: "\\t"

  defp escape(cp) when cp < 0x20 or cp in 0xD800..0xDFFF,
    do: "\\u" <> String.pad_leading(Integer.to_string(cp, 16) |> String.downcase(), 4, "0")

  defp escape(cp), do: <<cp::utf8>>

  # A value that is not a list, set or map, on one line; otherwise nil.
  defp scalar({:null}), do: "null"
  defp scalar({:bool, b}), do: to_string(b)
  defp scalar({:int, n}), do: "integer #{n}"
  defp scalar({:float, x}), do: "float #{float_text(x)}"

  defp scalar({:string, b}) do
    shown = text(b)
    if String.starts_with?(shown, "\""), do: "string " <> shown, else: "string, " <> shown
  end

  defp scalar({:digest, d}), do: digest(d)

  defp scalar({:digest, d, v}) do
    case scalar(v) do
      nil -> nil
      inner -> "#{inner} (#{digest(d)})"
    end
  end

  defp scalar(_), do: nil

  defp digest(d), do: "digest sha256:#{hex(d)}"

  defp header(v) do
    case {scalar(v), v} do
      {nil, {:digest, d, inner}} -> "#{header(inner)} (#{digest(d)})"
      {nil, {:list, items}} -> "list, " <> counted(items, "item", "items")
      {nil, {:set, items}} -> "set, " <> counted(items, "member", "members")
      {nil, {:map, entries}} -> "map, " <> counted(entries, "entry", "entries")
      {line, _} -> line
    end
  end

  defp counted([], _one, _many), do: "empty"
  defp counted(items, one, many), do: count(length(items), one, many)

  # The lines under a value's header: its items, members or entries.
  defp lines({:digest, _d, v}, indent), do: lines(v, indent)

  defp lines({kind, items}, indent) when kind in [:list, :set] do
    Enum.flat_map(items, fn item -> [indent <> header(item) | lines(item, indent <> @indent)] end)
  end

  defp lines({:map, entries}, indent) do
    Enum.flat_map(entries, fn {key, value} ->
      case scalar(key) do
        # A text key, quoted, as JSON writes it.
        "string \"" <> _ = shown ->
          entry(indent, String.replace_prefix(shown, "string ", ""), value)

        nil ->
          keyed(indent, key, value)

        shown ->
          entry(indent, shown, value)
      end
    end)
  end

  defp lines(_v, _indent), do: []

  defp entry(indent, key, value),
    do: ["#{indent}#{key}: #{header(value)}" | lines(value, indent <> @indent)]

  # An entry whose key is a list, set or map.
  defp keyed(indent, key, value) do
    deeper = indent <> @indent <> @indent

    ["#{indent}key: #{header(key)}" | lines(key, deeper)] ++
      ["#{indent}value: #{header(value)}" | lines(value, deeper)]
  end

  # An encoding as indented text, one value, item, member or entry a line.
  # `children` has the encodings of children written as their digests, by
  # digest, so that their contents are shown too.
  def show(e, children \\ %{}) do
    v = whole(e, children)
    Enum.join([header(v) | lines(v, @indent)], "\n")
  end
end
