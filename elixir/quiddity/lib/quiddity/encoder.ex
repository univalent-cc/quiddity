defmodule Quiddity.Encoder do
  @moduledoc """
  What a `Quiddity.Digester` implementation is given, to say what a value
  is in quiddity's data model (spec section 2).

  An implementation encodes exactly one value and returns the encoder.
  Most pass an Elixir term to `value/2`, which encodes it as
  `Quiddity.digest/2` reads it:

      defimpl Quiddity.Digester, for: Interval do
        def encode(%Interval{start: start, length: length}, _identity, encoder) do
          Quiddity.Encoder.value(encoder, %{"start" => start, "end" => start + length})
        end
      end

  The other functions encode values directly, including those no Elixir
  term represents: NaN and the infinities, a set with repeated members.

      defimpl Quiddity.Digester, for: Readings do
        def encode(%Readings{values: values}, _identity, encoder) do
          Quiddity.Encoder.set(encoder, fn set ->
            Enum.reduce(values, set, &Quiddity.Encoder.member(&2, &1))
          end)
        end
      end

  `list/2`, `set/2` and `map/2` take a function, which is given a builder
  and returns it after adding items, members or entries with `item/3`,
  `member/3` and `entry/4`, or their `_with` forms. The order of a set's
  members and of a map's entries does not count (spec 2.5).
  """

  alias Quiddity.{Encoding, Value}

  @opaque t :: %__MODULE__{
            mode: :value | :list | :set | :map,
            out: iodata,
            count: non_neg_integer,
            path: String.t(),
            setting: term,
            entries: nil | [{iodata, iodata}],
            whole: boolean,
            streams: boolean
          }
  defstruct mode: :value,
            out: [],
            count: 0,
            path: "$",
            setting: nil,
            entries: nil,
            whole: false,
            streams: false

  # --- Scalars -------------------------------------------------------------------

  @doc "Encodes null."
  @spec null(t) :: t
  def null(enc), do: Encoding.put_null(enc)

  @doc "Encodes a boolean."
  @spec bool(t, boolean) :: t
  def bool(enc, b) when is_boolean(b), do: Encoding.put(enc, Value.bool(b), :bool)

  @doc "Encodes an integer, of any size."
  @spec int(t, integer) :: t
  def int(enc, n) when is_integer(n), do: Encoding.put_int(enc, n)

  @doc """
  Encodes a number: a float, normalized (spec 2.2) so that one with an
  integer value is that integer, or `:nan`, `:infinity` or
  `:neg_infinity`, which the BEAM cannot hold as floats.
  """
  @spec float(t, float | :nan | :infinity | :neg_infinity) :: t
  def float(enc, x) when is_float(x) or x in [:nan, :infinity, :neg_infinity],
    do: Encoding.put_float(enc, x)

  @doc "Encodes a string: text or bytes, which are one kind (spec 2.3)."
  @spec string(t, binary) :: t
  def string(enc, s) when is_binary(s), do: Encoding.put(enc, Value.string(s), :string)

  # --- Elixir terms --------------------------------------------------------------

  @doc """
  Encodes an Elixir term as `Quiddity.digest/2` reads it: a struct through
  its own `Quiddity.Digester` implementation, under its primary identity,
  or under `identity` if one is given. Asking a struct for an identity its
  type doesn't have is an error; for any other term, `identity` is
  ignored, so that an optional field can be `nil`.
  """
  @spec value(t, term, atom) :: t
  def value(enc, term, identity \\ :primary) do
    Encoding.check!(enc, :value, :value)
    Encoding.encode_term(enc, term, identity)
  end

  # --- Lists -------------------------------------------------------------------

  @doc "Encodes a list, its items added in order by `fun` to the builder it is given."
  @spec list(t, (t -> t)) :: t
  def list(enc, fun) when is_function(fun, 1) do
    Encoding.check!(enc, :value, :list)
    # A list is written as its items come (Quiddity.Encoding.streams?/1).
    streams = Encoding.streams?(enc)
    out = if streams, do: Value.list_new(), else: []
    l = fun.(%__MODULE__{mode: :list, path: enc.path, out: out, streams: streams})

    Encoding.check!(
      l,
      :list,
      :list,
      "the function given to Quiddity.Encoder.list/2 must return its builder"
    )

    if l.streams,
      do: Encoding.put_streamed_list(enc, Value.list_close(l.out, l.count)),
      else: Encoding.put_list(enc, Enum.reverse(l.out))
  end

  @doc "Adds an item to a list: an Elixir term, encoded as `value/3` encodes it."
  @spec item(t, term, atom) :: t
  def item(l, term, identity \\ :primary) do
    Encoding.check!(l, :list, :item)
    one = Encoding.encode_term(Encoding.new("#{l.path}[#{l.count}]"), term, identity)
    add_item(l, one)
  end

  @doc "Adds an item to a list, encoded by `fun` with the encoder it is given."
  @spec item_with(t, (t -> t)) :: t
  def item_with(l, fun) when is_function(fun, 1) do
    Encoding.check!(l, :list, :item_with)
    one = Encoding.one!(fun.(Encoding.new("#{l.path}[#{l.count}]")), "item_with/2")
    add_item(l, one)
  end

  # An item's contribution, added to the list's running hash or, for a list
  # held, to its items.
  defp add_item(l, one) do
    c = Value.contribution(one.out)
    out = if l.streams, do: Value.list_push(l.out, c), else: [c | l.out]
    %{l | out: out, count: l.count + 1}
  end

  # --- Sets --------------------------------------------------------------------

  @doc """
  Encodes a set, its members added by `fun` to the builder it is given. Their
  order does not count, and repeated members are kept (spec 2.1).
  """
  @spec set(t, (t -> t)) :: t
  def set(enc, fun) when is_function(fun, 1) do
    Encoding.check!(enc, :value, :set)
    s = fun.(%__MODULE__{mode: :set, path: enc.path})

    Encoding.check!(
      s,
      :set,
      :set,
      "the function given to Quiddity.Encoder.set/2 must return its builder"
    )

    Encoding.put(enc, Value.set(Enum.reverse(s.out)), :set)
  end

  @doc "Adds a member to a set: an Elixir term, encoded as `value/3` encodes it."
  @spec member(t, term, atom) :: t
  def member(s, term, identity \\ :primary) do
    Encoding.check!(s, :set, :member)
    one = Encoding.encode_term(Encoding.new("#{s.path}[]"), term, identity)
    %{s | out: [Value.contribution(one.out) | s.out], count: s.count + 1}
  end

  @doc "Adds a member to a set, encoded by `fun` with the encoder it is given."
  @spec member_with(t, (t -> t)) :: t
  def member_with(s, fun) when is_function(fun, 1) do
    Encoding.check!(s, :set, :member_with)
    one = Encoding.one!(fun.(Encoding.new("#{s.path}[]")), "member_with/2")
    %{s | out: [Value.contribution(one.out) | s.out], count: s.count + 1}
  end

  # --- Maps --------------------------------------------------------------------

  @doc """
  Encodes a map, its entries added by `fun` to the builder it is given. Their
  order does not count, and entries whose keys are equal are all kept (spec
  2.1).
  """
  @spec map(t, (t -> t)) :: t
  def map(enc, fun) when is_function(fun, 1) do
    Encoding.check!(enc, :value, :map)
    m = fun.(%__MODULE__{mode: :map, path: enc.path})

    Encoding.check!(
      m,
      :map,
      :map,
      "the function given to Quiddity.Encoder.map/2 must return its builder"
    )

    Encoding.put_map(enc, Enum.reverse(m.out))
  end

  @doc """
  Adds an entry to a map: a key and a value, each an Elixir term encoded
  as `value/3` encodes it, the value under `identity` if one is given.
  """
  @spec entry(t, term, term, atom) :: t
  def entry(m, key, value, identity \\ :primary) do
    Encoding.check!(m, :map, :entry)
    k = Encoding.encode_term(Encoding.new(m.path), key, :primary)
    v = Encoding.encode_term(Encoding.new(Encoding.key_path(m.path, key)), value, identity)
    %{m | out: [entry_of(k, v) | m.out], count: m.count + 1}
  end

  @doc "Adds an entry to a map, its key and value encoded by `key_fun` and `value_fun`."
  @spec entry_with(t, (t -> t), (t -> t)) :: t
  def entry_with(m, key_fun, value_fun)
      when is_function(key_fun, 1) and is_function(value_fun, 1) do
    Encoding.check!(m, :map, :entry_with)
    k = Encoding.one!(key_fun.(Encoding.new(m.path)), "entry_with/3")
    v = Encoding.one!(value_fun.(Encoding.new(m.path)), "entry_with/3")
    %{m | out: [entry_of(k, v) | m.out], count: m.count + 1}
  end

  # An entry as a map holds it: its key's and value's contributions.
  defp entry_of(k, v), do: {Value.contribution(k.out), Value.contribution(v.out)}

  # --- For Quiddity.Encoding -------------------------------------------------------

  # A Quiddity.Digester implementation's encoding of `struct` in the place of
  # `enc`, given an encoder at "$" with `enc`'s setting: {:value, encoding};
  # under a field's setting, {:setting, encoder}, the encoder at `enc`'s
  # path; :none if it encoded no value; :not_encoder if it returned something
  # else. Here, where an encoder's fields are not opaque.
  @doc false
  def __implementation__(struct, identity, %__MODULE__{} = enc) do
    given = %{Encoding.new("$", enc.setting) | whole: enc.whole}

    case Quiddity.Digester.encode(struct, identity, given) do
      %__MODULE__{mode: :value, count: 1} = done when enc.setting != nil ->
        {:setting, %{done | path: enc.path}}

      %__MODULE__{mode: :value, count: 1} = done ->
        {:value, done.out}

      %__MODULE__{mode: :value, count: 0} ->
        :none

      _ ->
        :not_encoder
    end
  end
end
