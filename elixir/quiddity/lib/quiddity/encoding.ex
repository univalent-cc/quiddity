defmodule Quiddity.Encoding do
  @moduledoc false
  # What Quiddity.Encoder does underneath, and what quiddity itself uses of
  # it: making an encoder, reading its encoding back to hash it, adding
  # encodings quiddity made itself (the derive's, an identity's), and
  # Elixir terms as Quiddity.digest/2 reads them. Not for Quiddity.Digester
  # implementations, which use Quiddity.Encoder.

  alias Quiddity.{Encoder, Quantize, Value}

  # The digest of an encoding (spec 4.1), or of a long list given as its
  # contribution (Value.list_close/2).
  def digest(encoding), do: %Quiddity.Digest{bytes: Value.digest_bytes(encoding)}

  # An encoder for one value, at `path`. A derived struct's field is encoded
  # under its setting: {:quantize, step}, {:decimals, d}, :set (a list is a
  # set) or {:flatten, what} (a map's entries are kept for the containing
  # struct, `what` naming the other kind of value that may be flattened).
  # A setting is applied by quiddity's own code only: the standard
  # library's types, derived structs and Ash records. A value with a custom
  # Quiddity.Digester under a setting is an error, since quiddity cannot
  # know what it encodes.
  #
  # A list is written as its items come, so that nothing of them is held
  # (Value.list_new/0), and a long one is then given as its contribution
  # (spec 3.6), which is what a container or a digest takes of it. Only
  # new/0 makes an encoder whose value is wanted whole, for its bytes: a
  # list it encodes itself is kept whole; its children are not.
  def new, do: %Encoder{whole: true}
  def new(path, setting \\ nil), do: %Encoder{path: path, setting: setting}

  # The encoding an encoder holds.
  def encoding(%Encoder{} = enc), do: IO.iodata_to_binary(enc.out)

  # The encoding of an Elixir term, as one binary.
  def encode(term, identity \\ :primary, path \\ "$"),
    do: term |> iodata(identity, path, true) |> IO.iodata_to_binary()

  # The encoding of an Elixir term as iodata, whole if `whole`; otherwise,
  # for a long list, its contribution: for what hashes it or writes it into
  # a container.
  def iodata(term, identity \\ :primary, path \\ "$", whole \\ false),
    do: %{new(path) | whole: whole} |> encode_term(term, identity) |> Map.fetch!(:out)

  # Whether a list under `enc` is written as its items come: unless it is
  # wanted whole, or read as a set, which needs its members to sort them, or
  # refused under a setting.
  def streams?(%Encoder{whole: false, setting: nil}), do: true
  def streams?(_enc), do: false

  # A list written as it came: its encoding or its contribution (Value.list_close/2).
  def put_streamed_list(enc, encoding), do: place(enc, encoding, :list)

  # Adds an encoding quiddity made itself.
  def put_encoded(enc, encoding), do: put(enc, encoding, :value)

  # --- Values, under the encoder's setting --------------------------------------

  def put_null(%Encoder{setting: {:flatten, _}} = enc), do: put_entries(enc, [])
  def put_null(%Encoder{setting: :set} = enc), do: refuse(enc, "null")
  def put_null(enc), do: place(enc, Value.null(), :null)

  def put_int(%Encoder{setting: setting} = enc, n) do
    case setting do
      nil -> place(enc, Value.int(n), :int)
      {:quantize, step} -> place(enc, Value.int(Quantize.quantize(n, step)), :int)
      {:decimals, d} -> place(enc, Value.scalar(Quantize.decimals(n, d)), :int)
      _ -> refuse(enc, "an integer")
    end
  end

  def put_float(%Encoder{setting: setting} = enc, x) do
    scalar = if is_float(x), do: Value.normalize(x), else: {:float, x}

    case setting do
      nil -> place(enc, Value.scalar(scalar), :float)
      {:quantize, step} -> place(enc, Value.scalar(Quantize.quantize(scalar, step)), :float)
      {:decimals, d} -> place(enc, Value.scalar(Quantize.decimals(scalar, d)), :float)
      _ -> refuse(enc, "a number")
    end
  end

  # A list of its items' contributions, or a set of them under encode_as: :set.
  def put_list(%Encoder{setting: :set} = enc, items),
    do: place(%{enc | setting: nil}, Value.set(items), :set)

  def put_list(%Encoder{setting: nil} = enc, items),
    do: place(enc, Value.list(items), :list)

  def put_list(enc, _items), do: refuse(enc, "a list")

  # A map of its entries' {key, value} contributions, or its entries kept for
  # the containing struct under flatten.
  def put_map(%Encoder{setting: {:flatten, _}} = enc, entries), do: put_entries(enc, entries)
  def put_map(%Encoder{setting: nil} = enc, entries), do: place(enc, Value.map(entries), :map)
  def put_map(enc, _entries), do: refuse(enc, "a map")

  # Any other value: a boolean, a string, a set.
  def put(%Encoder{setting: nil} = enc, encoding, what), do: place(enc, encoding, what)
  def put(enc, _encoding, what), do: refuse(enc, describe_value(what))

  defp put_entries(%Encoder{mode: :value, count: 0} = enc, entries),
    do: %{enc | entries: entries, count: 1}

  defp put_entries(enc, _entries), do: place(enc, [], :map)

  defp describe_value(:bool), do: "a boolean"
  defp describe_value(:string), do: "a string"
  defp describe_value(:set), do: "a set"
  defp describe_value(_), do: "a value"

  # A value the encoder's setting does not apply to.
  def refuse(%Encoder{setting: setting}, what) do
    case setting do
      {:quantize, _} ->
        raise %Quiddity.Error{
          path: "$",
          message: "quantize applies to integers and times, not #{what}"
        }

      {:decimals, _} ->
        raise %Quiddity.Error{path: "$", message: "decimals applies to numbers, not #{what}"}

      :set ->
        raise %Quiddity.Error{path: "$", message: "encode_as: :set needs a list, not #{what}"}

      {:flatten, kind} ->
        raise %Quiddity.Error{
          path: "$",
          message: "a flattened field must be a map or a #{kind}, not #{what}"
        }
    end
  end

  # The names of the identities a Quiddity.Digester implementation declares
  # with identities/0; without it, a type has the primary identity alone
  # (but see any_identity?/1).
  def identities(impl) do
    if Code.ensure_loaded?(impl) and function_exported?(impl, :identities, 0),
      do: impl.identities(),
      else: [:primary]
  end

  # The path of the value under `key` in the map at `path`.
  def key_path(path, key) do
    case Value.scalar_of(key) do
      text when is_binary(text) -> "#{path}.#{text}"
      {:not_scalar, _} -> "#{path}.#{inspect(key)}"
      scalar -> "#{path}.#{inspect(scalar)}"
    end
  end

  defp place(%Encoder{mode: :value, count: 0} = enc, encoding, _what),
    do: %{enc | out: [enc.out, encoding], count: 1}

  defp place(%Encoder{mode: :value}, _encoding, what),
    do: raise(ArgumentError, "an encoder holds one value, and #{what} would be a second")

  defp place(%Encoder{mode: mode}, _encoding, what),
    do: raise(ArgumentError, "#{what} is a value, not a #{mode} builder's #{child(mode)}")

  defp child(:list), do: "item; use item/3"
  defp child(:set), do: "member; use member/3"
  defp child(:map), do: "entry; use entry/4"

  def check!(enc, mode, what, message \\ nil)

  def check!(%Encoder{mode: mode}, mode, _what, _message), do: :ok

  def check!(%Encoder{mode: actual}, _mode, what, nil),
    do: raise(ArgumentError, "#{what} cannot be used on a #{describe(actual)}")

  def check!(_other, _mode, _what, message), do: raise(ArgumentError, message)

  defp describe(:value), do: "encoder for a value"
  defp describe(mode), do: "#{mode} builder"

  # An encoder that `fun` was given for one value, which it must have encoded.
  def one!(%Encoder{mode: :value, count: 1} = enc, _what), do: enc

  def one!(%Encoder{mode: :value, count: 0}, what),
    do: raise(ArgumentError, "the function given to Quiddity.Encoder.#{what} encoded no value")

  def one!(_other, what),
    do:
      raise(
        ArgumentError,
        "the function given to Quiddity.Encoder.#{what} must return its encoder"
      )

  # --- Elixir terms, as Quiddity.digest/2 reads them -------------------------------

  def encode_term(enc, nil, _identity), do: put_null(enc)
  def encode_term(enc, b, _identity) when is_boolean(b), do: put(enc, Value.bool(b), :bool)
  def encode_term(enc, n, _identity) when is_integer(n), do: put_int(enc, n)
  def encode_term(enc, x, _identity) when is_float(x), do: put_float(enc, x)
  def encode_term(enc, s, _identity) when is_binary(s), do: put(enc, Value.string(s), :string)

  def encode_term(enc, a, _identity) when is_atom(a),
    do: put(enc, Value.string(Atom.to_string(a)), :string)

  # A list's items, and a map's keys and values, are encoded under the
  # identity the list or map is: a field's identity applies to the values
  # it holds.
  def encode_term(enc, list, identity) when is_list(list) do
    if streams?(enc),
      do: put_streamed_list(enc, stream_items(list, enc.path, identity, 0, Value.list_new())),
      else: put_list(enc, list_items(list, enc.path, identity, 0, []))
  end

  # Its decimal text, as Elixir's JSON writes it (history/ELIXIR.md, P5).
  # Quiddity does not depend on the decimal package, so it cannot implement
  # Quiddity.Digester for it.
  def encode_term(enc, %{__struct__: Decimal} = d, _identity),
    do: put(enc, Value.string(Value.decimal_text(d)), :string)

  def encode_term(enc, %{__struct__: module} = struct, identity) do
    if impl = Quiddity.Digester.impl_for(struct) do
      check_implementation!(enc, impl, module, identity)

      # The implementation encodes at "$"; its errors' paths are put under ours.
      result =
        try do
          Quiddity.Digester.encode(struct, identity, %{new("$", enc.setting) | whole: enc.whole})
        rescue
          e in Quiddity.Error -> reraise %{e | path: nest(enc.path, e.path)}, __STACKTRACE__
        end

      case result do
        %Encoder{mode: :value, count: 1} = done when enc.setting != nil ->
          %{done | path: enc.path}

        %Encoder{mode: :value, count: 1} = done ->
          place(enc, done.out, :value)

        %Encoder{mode: :value, count: 0} ->
          raise %Quiddity.Error{
            path: enc.path,
            message: "#{inspect(module)}'s Quiddity.Digester encoded no value"
          }

        _ ->
          raise %Quiddity.Error{
            path: enc.path,
            message: "#{inspect(module)}'s Quiddity.Digester must return the encoder it was given"
          }
      end
    else
      raise %Quiddity.Error{
        path: enc.path,
        message:
          "#{inspect(module)} does not implement Quiddity.Digester; derive it with " <>
            "@derive Quiddity.Digester, or implement it"
      }
    end
  end

  # Keys that are distinct here but the same data-model value, as `:a` and
  # `"a"` or `1` and `1.0` are, are kept as entries with equal keys (spec 2.1).
  def encode_term(enc, %{} = map, identity) do
    entries =
      Enum.map(map, fn {k, v} ->
        key = encode_term(new(enc.path), k, identity)
        value = encode_term(new(key_path(enc.path, k)), v, identity)
        {Value.contribution(key.out), Value.contribution(value.out)}
      end)

    put_map(enc, entries)
  end

  def encode_term(enc, t, _identity) when is_tuple(t) do
    raise %Quiddity.Error{
      path: enc.path,
      message:
        "a tuple has no data-model value (a keyword list is a list of tuples); " <>
          "use a list or a map"
    }
  end

  def encode_term(enc, other, _identity) do
    raise %Quiddity.Error{path: enc.path, message: "#{inspect(other)} has no data-model value"}
  end

  defp stream_items([], _path, _identity, i, state), do: Value.list_close(state, i)

  defp stream_items([x | rest], path, identity, i, state) do
    item = encode_term(new("#{path}[#{i}]"), x, identity)

    stream_items(
      rest,
      path,
      identity,
      i + 1,
      Value.list_push(state, Value.contribution(item.out))
    )
  end

  defp list_items([], _path, _identity, _i, acc), do: Enum.reverse(acc)

  defp list_items([x | rest], path, identity, i, acc) do
    item = encode_term(new("#{path}[#{i}]"), x, identity)
    list_items(rest, path, identity, i + 1, [Value.contribution(item.out) | acc])
  end

  defp list_items(_improper, path, _identity, _i, _acc),
    do: raise(%Quiddity.Error{path: path, message: "an improper list has no data-model value"})

  # Whether a Quiddity.Digester implementation is quiddity's own: for a
  # standard library type, a derived struct or an Ash record.
  defp check_implementation!(enc, impl, module, identity) do
    # An implementation is only asked for identities its type has.
    # Quiddity's own implementations for the standard library's types digest
    # a value alike under every identity (a MapSet passes the identity on to
    # its members, as a list or a map does), so they take any.
    unless identity in identities(impl) or any_identity?(impl) do
      raise %Quiddity.Error{
        path: enc.path,
        message: "#{inspect(module)} has no identity #{inspect(identity)}"
      }
    end

    # A field's setting is passed on to quiddity's own implementations only
    # (see new/2).
    if enc.setting != nil and not quiddity_implementation?(impl) do
      refuse(enc, "a #{inspect(module)}, which has its own Quiddity.Digester")
    end
  end

  # Quiddity's own implementation for a standard library type: one that
  # lists no identities, as a derived implementation does.
  defp any_identity?(impl),
    do: quiddity_implementation?(impl) and not function_exported?(impl, :identities, 0)

  defp quiddity_implementation?(impl),
    do: Code.ensure_loaded?(impl) and function_exported?(impl, :__quiddity_implementation__, 0)

  defp nest(prefix, "$" <> rest), do: prefix <> rest
  defp nest(prefix, _), do: prefix
end
