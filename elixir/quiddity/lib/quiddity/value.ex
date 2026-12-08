defmodule Quiddity.Value do
  @moduledoc false
  # The encoding of the data model (spec section 3), as iodata, and the one
  # value of a scalar, which quantization and identities' conversions work
  # on. Values are encoded as they are walked: no
  # data-model value is built for a whole term. Only a map's entries and a
  # set's members are held, as encodings, until they are sorted (spec 2.5).
  #
  # A scalar is nil, a boolean, an integer, a float (never one with an
  # integer value), {:float, :nan | :infinity | :neg_infinity}, a binary,
  # {:instant, nanoseconds} or {:duration, nanoseconds}. Instants and
  # durations encode as integers; they are kept apart so that an identity's
  # instant and duration kinds can accept them as they are.

  import Bitwise, only: [band: 2]
  require Bitwise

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

  @epoch ~N[1970-01-01 00:00:00]

  # --- Encodings ---------------------------------------------------------------

  def null, do: <<@t_null>>
  def bool(true), do: <<@t_true>>
  def bool(false), do: <<@t_false>>

  # Minimal two's-complement big-endian bytes, then the length and tag
  # (spec 3.4).
  def int(n) when is_integer(n) do
    magnitude = if n >= 0, do: n, else: -n - 1
    bytes = :binary.encode_unsigned(magnitude)

    size =
      if band(:binary.first(bytes), 0x80) != 0, do: byte_size(bytes) + 1, else: byte_size(bytes)

    <<n::signed-big-size(size * 8), size::64, @t_int>>
  end

  def float(x) when is_float(x) do
    case normalize(x) do
      n when is_integer(n) -> int(n)
      x -> <<x::float-big-64, @t_float>>
    end
  end

  def float(:nan), do: <<0x7FF8000000000000::64, @t_float>>
  def float(:infinity), do: <<0x7FF0000000000000::64, @t_float>>
  def float(:neg_infinity), do: <<0xFFF0000000000000::64, @t_float>>

  def string(s) when is_binary(s), do: [s, <<byte_size(s)::64, @t_string>>]

  # A container writes a child whose encoding is at most this many bytes as
  # it is, and a longer one as its digest (spec 3.6).
  @inline_max 32
  @value_prefix "quiddity/1/value"
  @recording :quiddity_recording

  # C(x) (spec 3.6): how a container writes a child whose encoding is
  # `encoding`. Its encoding if that is at most 32 bytes, otherwise its
  # digest and the tag 0x22. A container takes each child's contribution as
  # soon as the child is encoded, so that it holds its children's
  # contributions and nothing more. The child's encoding holds only its own
  # children's contributions, and long scalars, which iodata refers to
  # rather than copies.
  #
  # A list written as it comes (list_new/0) is given as its contribution
  # already when it is long: 33 bytes ending with 0x22, which no encoding
  # ends with (spec 3.1), so it is kept as it is.
  def contribution(encoding) do
    case IO.iodata_length(encoding) do
      n when n <= @inline_max ->
        IO.iodata_to_binary(encoding)

      n when n == @inline_max + 1 ->
        b = IO.iodata_to_binary(encoding)
        if :binary.last(b) == @t_digest, do: b, else: hash_contribution(b)

      _ ->
        hash_contribution(encoding)
    end
  end

  defp hash_contribution(encoding) do
    digest = :crypto.hash(:sha256, [@value_prefix, encoding])

    if children = Process.get(@recording),
      do: Process.put(@recording, Map.put(children, digest, IO.iodata_to_binary(encoding)))

    <<digest::binary, @t_digest>>
  end

  # For Quiddity.explain/2: runs `f` while recording the encoding of each
  # child written as its digest (spec 3.6), by that digest, so that its
  # contents can be shown. While recording, lists are kept whole rather
  # than written as their items come (list_new/0), so that their encodings
  # are recorded too. Returns `f`'s result and the encodings.

  def recording(f) do
    previous = Process.put(@recording, %{})

    try do
      result = f.()
      {result, Process.get(@recording)}
    after
      if previous, do: Process.put(@recording, previous), else: Process.delete(@recording)
    end
  end

  # The digest S(v) (spec 4.1) of a value given as contribution/1 takes it:
  # its encoding, or a list's contribution.
  def digest_bytes(encoding) do
    case contribution(encoding) do
      <<digest::binary-32, @t_digest>> -> digest
      short -> :crypto.hash(:sha256, [@value_prefix, short])
    end
  end

  # A list of its items' contributions, in order, all given at once: for a
  # list whose encoding is wanted whole.
  def list(contributions), do: [contributions, <<length(contributions)::64, @t_list>>]

  # A list written as its items come, holding at most 32 bytes of their
  # contributions, and past that their running hash, so that nothing of the
  # items is held (spec 3.6). list_push/2 adds an item's contribution, and
  # list_close/2 gives the list's encoding, if it is at most 32 bytes, or
  # else its contribution.
  def list_new, do: if(Process.get(@recording), do: {:whole, []}, else: {:short, [], 0})

  def list_push({:whole, acc}, c), do: {:whole, [acc, c]}

  def list_push({:short, acc, n}, c) when n + byte_size(c) <= @inline_max,
    do: {:short, [acc, c], n + byte_size(c)}

  def list_push({:short, acc, _n}, c),
    do: {:hash, :crypto.hash_init(:sha256) |> :crypto.hash_update([@value_prefix, acc, c])}

  def list_push({:hash, h}, c), do: {:hash, :crypto.hash_update(h, c)}

  def list_close({:whole, acc}, count), do: contribution([acc, <<count::64, @t_list>>])

  def list_close(state, count) do
    tail = <<count::64, @t_list>>

    case list_push(state, tail) do
      {:short, acc, _n} -> IO.iodata_to_binary(acc)
      {:hash, h} -> <<:crypto.hash_final(h)::binary, @t_digest>>
    end
  end

  # A set of its members' contributions, in canonical order (spec 2.5).
  def set(contributions) do
    sorted = Enum.sort(contributions)
    [sorted, <<length(sorted)::64, @t_set>>]
  end

  # A map of its entries' contributions, as {key, value}, in canonical order:
  # by the key's, then the value's (spec 2.5).
  def map(entries) do
    sorted = entries |> Enum.sort() |> Enum.map(fn {k, v} -> [k, v] end)
    [sorted, <<length(sorted)::64, @t_map>>]
  end

  # The encoding of a scalar.
  def scalar(nil), do: null()
  def scalar(b) when is_boolean(b), do: bool(b)
  def scalar(n) when is_integer(n), do: int(n)
  def scalar(x) when is_float(x), do: float(x)
  def scalar({:float, special}), do: float(special)
  def scalar(s) when is_binary(s), do: string(s)
  def scalar({:instant, n}) when is_integer(n), do: int(n)
  def scalar({:duration, n}) when is_integer(n), do: int(n)

  # Whether an encoding is that of null. Its length is checked first, so
  # that a long encoding is not copied to be looked at.
  def null?(encoding),
    do: IO.iodata_length(encoding) == 1 and IO.iodata_to_binary(encoding) == <<@t_null>>

  # Whether an encoding is that of an empty string, list, set or map.
  def empty?(encoding) do
    IO.iodata_length(encoding) == 9 and
      match?(
        <<0::64, tag>> when tag in [@t_string, @t_list, @t_set, @t_map],
        IO.iodata_to_binary(encoding)
      )
  end

  # --- Reading encodings back ------------------------------------------------------

  # The value of a scalar's encoding: nil, a boolean, an integer, a float,
  # {:float, special} or a binary. Identities use it to quantize the values
  # their own integer, number and time kinds have just encoded; otherwise
  # {:container, :list | :set | :map}.
  def decoded(encoding), do: encoding |> IO.iodata_to_binary() |> decode()

  defp decode(<<@t_null>>), do: nil
  defp decode(<<@t_false>>), do: false
  defp decode(<<@t_true>>), do: true
  defp decode(<<0x7FF8000000000000::64, @t_float>>), do: {:float, :nan}
  defp decode(<<0x7FF0000000000000::64, @t_float>>), do: {:float, :infinity}
  defp decode(<<0xFFF0000000000000::64, @t_float>>), do: {:float, :neg_infinity}
  defp decode(<<x::float-big-64, @t_float>>), do: x
  # A long list written as it came, given as its contribution (list_close/2).
  defp decode(<<_::binary-32, @t_digest>>), do: {:container, :list}
  defp decode(b), do: scalar_tail(b)

  defp scalar_tail(b) do
    size = byte_size(b) - 9
    <<body::binary-size(size), _n::64, tag>> = b

    case tag do
      @t_int when size == 0 -> 0
      @t_int -> :binary.decode_unsigned(body) |> signed(size)
      @t_string -> body
      @t_list -> {:container, :list}
      @t_set -> {:container, :set}
      @t_map -> {:container, :map}
    end
  end

  defp signed(n, size) do
    bits = size * 8
    if n >= Bitwise.bsl(1, bits - 1), do: n - Bitwise.bsl(1, bits), else: n
  end

  # --- The one value of a scalar term --------------------------------------------

  # The data-model value of `term` if it is a scalar (see the module
  # comment); otherwise {:not_scalar, what}, `what` naming its kind for
  # messages.
  def scalar_of(nil), do: nil
  def scalar_of(b) when is_boolean(b), do: b
  def scalar_of(n) when is_integer(n), do: n
  def scalar_of(x) when is_float(x), do: normalize(x)
  def scalar_of(s) when is_binary(s), do: s
  def scalar_of(a) when is_atom(a), do: Atom.to_string(a)
  def scalar_of(%Quiddity.Digest{} = d), do: to_string(d)
  def scalar_of(%DateTime{} = dt), do: {:instant, DateTime.to_unix(dt, :nanosecond)}
  def scalar_of(%NaiveDateTime{} = dt), do: {:instant, naive_ns(dt)}
  def scalar_of(%Time{} = t), do: {:duration, time_ns(t)}
  def scalar_of(%Date{} = d), do: date_text(d)
  def scalar_of(%Duration{} = d), do: {:duration, duration_ns(d)}
  def scalar_of(%{__struct__: Decimal} = d), do: decimal_text(d)
  def scalar_of(list) when is_list(list), do: {:not_scalar, "a list"}
  def scalar_of(%MapSet{}), do: {:not_scalar, "a set"}
  def scalar_of(%{__struct__: module}), do: {:not_scalar, "a #{inspect(module)}"}
  def scalar_of(%{}), do: {:not_scalar, "a map"}
  def scalar_of(t) when is_tuple(t), do: {:not_scalar, "a tuple"}
  def scalar_of(other), do: {:not_scalar, inspect(other)}

  # A calendar date as the text of that day in the ISO 8601 calendar (spec
  # 2.8): `YYYY-MM-DD` for a year from 0 to 9999, and otherwise a sign and
  # the year in at least six digits, as ECMAScript writes it.
  def date_text(%Date{} = d) do
    %Date{year: y} = iso = Date.convert!(d, Calendar.ISO)

    if y in 0..9999 do
      Date.to_iso8601(iso)
    else
      sign = if y < 0, do: "-", else: "+"
      year = y |> abs() |> Integer.to_string() |> String.pad_leading(6, "0")
      sign <> year <> String.slice(Date.to_iso8601(%{iso | year: 2000}), 4..-1//1)
    end
  end

  # A naive date-time is the instant it would be in UTC, and a time of day
  # the time since midnight (spec 2.6).
  def naive_ns(%NaiveDateTime{} = dt), do: NaiveDateTime.diff(dt, @epoch, :nanosecond)
  def time_ns(%Time{} = t), do: Time.diff(t, ~T[00:00:00], :nanosecond)

  # The General Decimal Arithmetic "to-scientific-string", as Elixir's JSON
  # writes it and as Python's str(Decimal) does, so that a decimal digests
  # alike in both; see history/ELIXIR.md, P5.
  # Decimal is an optional dependency, as Jason is: it is called only with a
  # Decimal, which exists only where the decimal package is loaded.
  @compile {:no_warn_undefined, Decimal}
  @dialyzer {:nowarn_function, decimal_text: 1}
  def decimal_text(d), do: Decimal.to_string(d)

  @doc """
  A `Duration` as integer nanoseconds (spec 2.6), each of its fields at a
  fixed length: a week of 7 days, a day of 86 400 seconds, a month of
  2 629 746 seconds and a year of 12 months, which are the mean Gregorian
  month and year. Each field keeps its own sign. The microsecond's
  precision is how it is displayed, and does not count.

  ## Examples

      iex> Quiddity.Value.duration_ns(Duration.new!(minute: 1, second: 30))
      90_000_000_000

      iex> Quiddity.Value.duration_ns(Duration.new!(hour: 1, minute: -30))
      1_800_000_000_000

      iex> Quiddity.Value.duration_ns(Duration.new!(month: 1))
      2_629_746_000_000_000
  """
  def duration_ns(%Duration{} = d) do
    {us, _precision} = d.microsecond

    seconds =
      (d.year * 12 + d.month) * 2_629_746 + (d.week * 7 + d.day) * 86_400 +
        d.hour * 3_600 + d.minute * 60 + d.second

    seconds * 1_000_000_000 + us * 1_000
  end

  @doc """
  A float as the data model holds it (spec 2.2): a finite float with an
  integer value is that integer.

  ## Examples

      iex> Quiddity.Value.normalize(-0.0)
      0

      iex> Quiddity.Value.normalize(1.5)
      1.5
  """
  def normalize(x) when is_float(x) do
    if x == Float.floor(x), do: trunc(x), else: x
  end
end
