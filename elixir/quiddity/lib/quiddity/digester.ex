defprotocol Quiddity.Digester do
  @moduledoc """
  How a type is digested: what its values are in quiddity's data model
  (spec section 2), under each of its identities.

  Derive it to digest a struct's fields, as `JSON.Encoder` and Jason are
  derived:

      defmodule MyApp.Book do
        @derive {Quiddity.Digester, except: [:last_opened]}
        defstruct [:title, :pages, :last_opened]
      end

  ## Options

  ### On the struct

  | Option | Meaning |
  |---|---|
  | `only: [...]`, `except: [...]` | The fields digested, as `JSON.Encoder`'s derive selects them. By default, every field. |
  | `domain: "label"` | A label hashed into every digest of the struct, so that its digests differ from those of other types with the same fields (spec 4.2). |
  | `rename_all: rule` | A case convention for every field's key, as serde and Ash name them: `:camel_case`, `:pascal_case`, `:snake_case`, `:kebab_case`, `:screaming_snake_case`, `:screaming_kebab_case`, `:lowercase` or `:uppercase`. A field's own `rename` takes precedence. |
  | `encode_as: :list` | Digest the struct as the list of its fields' values, in the order `defstruct` declares them, rather than as a map of keys and values: an object with `order` (spec 5.6). Its fields cannot be left out (`omit_nil`, `omit_empty`, `flatten`), since the list has a place for each. `:map` is the default. |
  | `transparent: true` | Digest the struct as the value of its one field. |
  | `variant_of: Union` | The struct is a variant of the tagged union `Union` (`Quiddity.Union`), and its value is tagged as the union's style says, wherever it is digested. A struct without fields is a unit variant. |
  | `label: "name"` or `label: n` | A variant's label: its name, rather than its module's last segment in the union's `rename_all`; or with the union's `encode_as: :int`, its discriminant. |
  | `fields: [name: [...]]` | Settings for single fields, by field name (below). |
  | `identities: [name: [...]]` | Additional identities, by name, each with `only`, `except` and `fields`. An identity's `only` or `except` replaces the field selection for it, and its `fields` settings are merged over the others, option by option. See `Quiddity.digest/2`. |

  ### On a field, under `fields:`

  | Option | Meaning |
  |---|---|
  | `skip: true` | Leave the field out. |
  | `rename: "key"` | Digest it under another key. |
  | `omit_nil: true` | Leave it out when it is `nil`, so that a field added later does not change the digests of existing values. |
  | `omit_empty: true` | Leave it out when it is `nil`, or an empty string, list, map or set. |
  | `quantize: n` | Round an integer, a `DateTime` or a duration down to a multiple of `n`, in nanoseconds for times (`1_000_000_000` is to the second). |
  | `decimals: d` | Round a float down to `d` decimal places (to hundreds with `d: -2`), taking it as the shortest decimal that reads back as it, and one equal to an integer as that integer. |
  | `encode_as: :set` | Digest a list as a set: the order of its items does not count. Repeated items are kept. |
  | `flatten: true` | Digest the members of a map or a struct as members of the containing struct's map; `nil` adds none. A key that appears twice is an error; a field that is skipped or omitted writes no key, so it cannot clash (spec 5.11). A flattened struct's fields export as the containing struct's; a flattened map, or a struct that may be `nil`, cannot be exported, since no object kind describes its members. |
  | `identity: name` | Digest a nested struct under its identity `name`: the field's value, or each struct in the list, map or `MapSet` it holds. |
  | `kind: kind` | The field's kind in the struct's exported identity (`Quiddity.identity/2`). By default, the kind the struct's `@type t` typespec gives the field, or `:any` without one. |

  ## Custom types

  A custom implementation of this protocol defines what a type's values
  are digested as. `encode/3` is given the value, the name of the identity
  being digested (`:primary` unless another was asked for), and a
  `Quiddity.Encoder`. It encodes exactly one value and returns the
  encoder:

      defimpl Quiddity.Digester, for: Interval do
        def encode(%Interval{start: start, length: length}, _identity, encoder) do
          Quiddity.Encoder.value(encoder, %{"start" => start, "end" => start + length})
        end
      end

  A type has one identity, `:primary`, unless its implementation lists its
  identities in a function `identities/0`, as a derived implementation
  does. `encode/3` is only called with a name the type has; asking for any
  other is an error:

      defimpl Quiddity.Digester, for: Interval do
        def identities, do: [:primary, :length]

        def encode(%Interval{length: length}, :length, encoder),
          do: Quiddity.Encoder.int(encoder, length)

        def encode(%Interval{start: start, length: length}, :primary, encoder),
          do: Quiddity.Encoder.value(encoder, %{"start" => start, "end" => start + length})
      end

  `Quiddity.Encoder.value/2` encodes any Elixir term as `Quiddity.digest/2`
  reads it. The encoder's other functions encode values directly, including
  those no Elixir term represents, such as NaN.

  Quiddity implements the protocol for `DateTime`, `NaiveDateTime`, `Date`,
  `Time`, `Duration` and `MapSet`. A `Decimal` is digested as its decimal
  text. These take any identity name, and digest a value alike under each
  (a `MapSet`'s members are digested under it), so that a field's
  `identity:` can reach them in a list or a map.

  ## Under a `Quiddity.Identity`

  Where an identity gives a struct the kind `:any`, the struct is digested
  by its implementation of this protocol. Under any other kind the identity
  takes precedence: the struct is read as a map of its fields, as the
  identity reads any map. The standard library's types are read as the
  values they represent: a `DateTime` is an instant, read by the `:instant`
  kind.
  """

  @doc """
  Encodes `value` under the identity named `identity` (`:primary` for the
  primary identity), and returns the encoder.
  """
  @spec encode(t, atom, Quiddity.Encoder.t()) :: Quiddity.Encoder.t()
  def encode(value, identity, encoder)

  # `@derive {Quiddity.Digester, opts}`: the options are checked and resolved
  # when the struct is compiled. The generated implementation calls shared
  # code, and the struct's module gets its configuration as __quiddity__/1,
  # for domains and for exporting its identity.
  @doc false
  defmacro __deriving__(module, opts) do
    fields =
      module
      |> Macro.struct_info!(__CALLER__)
      |> Enum.map(& &1.field)

    config = Quiddity.Derive.config!(module, fields, opts)

    quote do
      @doc false
      def __quiddity__(:config), do: unquote(Macro.escape(config))
      def __quiddity__({:domain, _identity}), do: Quiddity.Derive.domain(__quiddity__(:config))
      def __quiddity__({:identity, name}), do: Quiddity.Derive.export!(__MODULE__, name)

      defimpl Quiddity.Digester, for: unquote(module) do
        @config unquote(Macro.escape(config))

        def identities, do: unquote(Map.keys(config.identities))

        @doc false
        def __quiddity_implementation__, do: true

        def encode(value, identity, encoder),
          do: Quiddity.Derive.encode(value, identity, @config, encoder)
      end
    end
  end
end

# The standard library's types, through the encoder. Each is the data-model
# value spec 2.6 gives it; see Quiddity.Value.
defimpl Quiddity.Digester, for: DateTime do
  @doc false
  def __quiddity_implementation__, do: true

  def encode(dt, _identity, encoder),
    do: Quiddity.Encoder.int(encoder, DateTime.to_unix(dt, :nanosecond))
end

defimpl Quiddity.Digester, for: NaiveDateTime do
  @doc false
  def __quiddity_implementation__, do: true

  # The instant it would be in UTC.
  def encode(dt, _identity, encoder),
    do: Quiddity.Encoder.int(encoder, Quiddity.Value.naive_ns(dt))
end

defimpl Quiddity.Digester, for: Time do
  @doc false
  def __quiddity_implementation__, do: true

  # The duration since midnight.
  def encode(t, _identity, encoder), do: Quiddity.Encoder.int(encoder, Quiddity.Value.time_ns(t))
end

defimpl Quiddity.Digester, for: Duration do
  @doc false
  def __quiddity_implementation__, do: true

  def encode(d, _identity, encoder),
    do: Quiddity.Encoder.int(encoder, Quiddity.Value.duration_ns(d))
end

defimpl Quiddity.Digester, for: Date do
  @doc false
  def __quiddity_implementation__, do: true

  def encode(d, _identity, encoder),
    do: Quiddity.Encoder.string(encoder, Quiddity.Value.date_text(d))
end

defimpl Quiddity.Digester, for: MapSet do
  @doc false
  def __quiddity_implementation__, do: true

  # Its members under the identity the set is, as a list's items are.
  def encode(set, identity, encoder),
    do:
      Quiddity.Encoder.set(encoder, fn s ->
        Enum.reduce(set, s, &Quiddity.Encoder.member(&2, &1, identity))
      end)
end

defimpl Quiddity.Digester, for: Quiddity.Digest do
  @doc false
  def __quiddity_implementation__, do: true

  # The string of its text form (spec 6.2).
  def encode(d, _identity, encoder), do: Quiddity.Encoder.string(encoder, to_string(d))
end
