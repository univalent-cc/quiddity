defmodule Quiddity.Identity.Apply do
  @moduledoc false
  # Applying an identity to a source value (spec 5.4 to 5.8), producing its
  # encoding as the source is walked. Sources are Elixir terms, read as
  # Quiddity.digest/2 reads them: an atom is the string of its name, a map
  # an object whose member names are its keys, a DateTime an instant. Only
  # what the identity reads is walked.
  #
  # A struct is digested by its own Quiddity.Digester implementation under
  # `any`; under any other kind the identity takes precedence, and the
  # struct is read as a map of its fields. The standard library's types are
  # source values, read as what they represent.

  alias Quiddity.{Encoding, Quantize, Value}
  alias Quiddity.Identity.{Load, Text}

  @units %{"s" => 1_000_000_000, "ms" => 1_000_000, "us" => 1_000, "ns" => 1}
  @max_digits 4096
  @builtins [DateTime, NaiveDateTime, Date, Time, Duration, MapSet, Decimal, Quiddity.Digest]

  defp fail!(path, message), do: raise(%Quiddity.Error{path: path, message: message})

  # The digest of `value` under the identity `id`, in the identity's domain.
  def digest!(%Quiddity.Identity{} = id, value) do
    digest = id.root |> read(value, id.definitions, "$", false) |> Quiddity.Encoding.digest()
    if id.domain, do: Quiddity.Digest.in_domain(digest, id.domain), else: digest
  end

  # The encoding of `source` under the kind `root`, as iodata, whole. To
  # digest, a list is written as its items come instead, and a long one is
  # given as its contribution (Value.list_new/0): `whole` says which, and
  # applies to the value read, not to its children, which always are.
  def apply!(root, defs, source), do: read(root, source, defs, "$", true)

  # --- Sources -----------------------------------------------------------------

  # A source's type (spec 5.2) and what is read of it: the data-model value
  # of a scalar (Quiddity.Value.scalar_of/1), or the term of a container.
  defp classify(%MapSet{} = s, _path), do: {"set", s}

  defp classify(%{__struct__: m} = s, path) when m in @builtins,
    do: s |> Value.scalar_of() |> scalar_type(s, path)

  defp classify(%{__struct__: _}, _path),
    do: raise("unreachable: typed values are read by typed/5")

  defp classify(%{} = s, _path), do: {"object", s}
  defp classify(s, path) when is_list(s), do: {"array", proper!(s, path)}

  defp classify(t, path) when is_tuple(t),
    do:
      fail!(
        path,
        "a tuple has no data-model value (a keyword list is a list of tuples); use a list or a map"
      )

  defp classify(s, path), do: s |> Value.scalar_of() |> scalar_type(s, path)

  defp scalar_type(nil, _s, _path), do: {"null", nil}
  defp scalar_type(b, _s, _path) when is_boolean(b), do: {"boolean", b}
  defp scalar_type(n, _s, _path) when is_number(n), do: {"number", n}
  defp scalar_type(s, _s, _path) when is_binary(s), do: {"string", s}
  defp scalar_type({:instant, _} = v, _s, _path), do: {"instant", v}
  defp scalar_type({:duration, _} = v, _s, _path), do: {"duration", v}

  defp scalar_type({:not_scalar, _}, s, path),
    do: fail!(path, "#{inspect(s)} has no data-model value")

  defp proper!(list, path) do
    _ = length(list)
    list
  rescue
    ArgumentError -> fail!(path, "an improper list has no data-model value")
  end

  defp typed?(%{__struct__: m}) when m not in @builtins, do: true
  defp typed?(_), do: false

  # The members of a source object, by name, each with the list of its
  # values: a name given more than once, as `:a` and `"a"` are, keeps each.
  # A name is the data-model value of a scalar key (an atom is its name's
  # string), or the encoding of any other key.
  defp object_members(map) do
    Enum.group_by(map, fn {k, _} -> member_name(k) end, &elem(&1, 1))
  end

  defp member_name(k) do
    case Value.scalar_of(k) do
      {:not_scalar, _} -> {:encoded, Encoding.encode(k)}
      name -> name
    end
  end

  # The one value of the member `name`, or nil if there is none; a member
  # given more than once is an error where a single value is needed.
  defp only!(members, name, path) do
    case Map.get(members, name, []) do
      [] -> nil
      [x] -> x
      _ -> fail!(path, "the member #{inspect(name)} is given more than once")
    end
  end

  defp claims(k, defs), do: Load.claims!(k, defs)
  defp resolve(k, defs), do: Load.resolve(k, defs, "$")

  # --- Kinds -------------------------------------------------------------------

  defp read(k, s, defs, path, whole \\ false) do
    if typed?(s), do: typed(k, s, defs, path, whole), else: read_plain(k, s, defs, path, whole)
  end

  defp read_plain(%{"ref" => name}, s, defs, path, whole),
    do: read(Map.fetch!(defs, name), s, defs, path, whole)

  defp read_plain(%{"union" => alts}, s, defs, path, whole) do
    {t, v} = classify(s, path)
    objects = Enum.filter(alts, &match?(%{"object" => _}, resolve(&1, defs)))

    if t == "object" and length(objects) > 1 do
      names = v |> object_members() |> Map.keys()

      fit =
        Enum.find(objects, fn a ->
          %{"object" => o} = resolve(a, defs)

          Enum.all?(names, &Map.has_key?(o["fields"], &1)) and
            Enum.all?(Load.required(o, defs), &(&1 in names))
        end)

      cond do
        fit != nil ->
          read(fit, s, defs, path, whole)

        conv = Enum.find(alts, &("object" in elem(claims(&1, defs), 1))) ->
          read(conv, s, defs, path, whole)

        true ->
          fail!(path, "the object fits none of the union's object alternatives")
      end
    else
      alt =
        Enum.find(alts, &(t in elem(claims(&1, defs), 0))) ||
          Enum.find(alts, &(t in elem(claims(&1, defs), 1)))

      if alt,
        do: read(alt, s, defs, path, whole),
        else: fail!(path, "no alternative of the union accepts a #{t}")
    end
  end

  defp read_plain(k, s, defs, path, whole) do
    case Load.kind_name!(k, path) do
      "any" ->
        Encoding.iodata(s, :primary, path, whole)

      name ->
        {t, v} = classify(s, path)
        {native, conv} = claims(k, defs)
        unless t in native or t in conv, do: fail!(path, "#{name} does not accept #{article(t)}")

        if name == "list" and whole,
          do: Value.list(items(k["list"], v, defs, path)),
          else: read_kind(name, k, v, t, defs, path)
    end
  end

  defp read_kind("null", _k, _v, _t, _defs, _path), do: Value.null()
  defp read_kind("bool", _k, v, "boolean", _defs, _path), do: Value.bool(v)
  defp read_kind("bool", _k, v, "string", _defs, path), do: Value.bool(ok!(Text.bool(v), path))

  defp read_kind("integer", _k, v, "number", _defs, path) do
    if is_integer(v), do: Value.int(v), else: fail!(path, "not an integer: #{inspect(v)}")
  end

  defp read_kind("integer", _k, v, "string", _defs, path) do
    case Text.decimal(Text.trim(v)) do
      {_m, e} when e > @max_digits -> fail!(path, "out of range: #{inspect(v)}")
      _ -> Value.int(ok!(Text.integer(v), path))
    end
  end

  defp read_kind("number", _k, v, "number", _defs, _path), do: Value.scalar(v)

  defp read_kind("number", _k, v, "string", _defs, path),
    do: Value.scalar(ok!(Text.number(v), path))

  defp read_kind("string", _k, v, _t, _defs, _path), do: Value.scalar(v)
  defp read_kind("uuid", _k, v, _t, _defs, path), do: Value.scalar(ok!(Text.uuid(v), path))
  defp read_kind("path", _k, v, "string", _defs, _path), do: Value.string(v)

  defp read_kind("path", _k, v, "object", _defs, path) do
    case object_members(v) do
      %{"Unix" => [units]} = m when map_size(m) == 1 ->
        units |> path_units(255, path) |> :binary.list_to_bin() |> Value.string()

      %{"Windows" => [units]} = m when map_size(m) == 1 ->
        units |> path_units(65_535, path) |> Text.wtf8() |> Value.string()

      _ ->
        fail!(path, "a path object has exactly one member, Unix or Windows")
    end
  end

  defp read_kind("bytes", _k, items, "array", _defs, path) do
    case byte_values(items, 255) do
      {:ok, bytes} -> Value.string(:binary.list_to_bin(bytes))
      :error -> fail!(path, "bytes must be integers from 0 to 255")
    end
  end

  defp read_kind("bytes", k, v, "string", _defs, path) do
    bytes =
      if k["bytes"]["text"] == "hex", do: ok!(Text.hex(v), path), else: ok!(Text.base64(v), path)

    Value.string(bytes)
  end

  defp read_kind(name, k, v, t, _defs, path) when name in ["instant", "duration"],
    do: Value.int(time(v, t, k[name]["unit"], name, path))

  # Written as its items come: nothing of them is held (Value.list_new/0).
  defp read_kind("list", k, v, _t, defs, path) do
    {state, n} =
      Enum.reduce(v, {Value.list_new(), 0}, fn x, {state, i} ->
        c = Value.contribution(read(k["list"], x, defs, "#{path}[#{i}]"))
        {Value.list_push(state, c), i + 1}
      end)

    Value.list_close(state, n)
  end

  defp read_kind("set", k, v, _t, defs, path), do: Value.set(items(k["set"], v, defs, path))

  defp read_kind("tuple", k, items, "array", defs, path) do
    kinds = k["tuple"]

    if length(kinds) != length(items),
      do: fail!(path, "expected #{length(kinds)} items, found #{length(items)}")

    contributions =
      Enum.zip(kinds, items)
      |> Enum.with_index()
      |> Enum.map(fn {{kk, x}, i} -> Value.contribution(read(kk, x, defs, "#{path}[#{i}]")) end)

    Value.list(contributions)
  end

  defp read_kind("map", k, map, "object", defs, path) do
    %{"key" => key_kind, "value" => value_kind} = k["map"]

    map
    |> Enum.map(fn {key, x} ->
      p = Encoding.key_path(path, key)

      {Value.contribution(read(key_kind, key, defs, p)),
       Value.contribution(read(value_kind, x, defs, p))}
    end)
    |> Value.map()
  end

  defp read_kind("object", k, map, _t, defs, path),
    do: k["object"] |> object(object_members(map), defs, path) |> encode_object()

  defp read_kind("tagged", k, v, t, defs, path), do: tagged(k["tagged"], v, t, defs, path)

  # Items' contributions (spec 3.6), each taken as soon as the item is read.
  defp items(kind, xs, defs, path) do
    xs
    |> Enum.with_index()
    |> Enum.map(fn {x, i} -> Value.contribution(read(kind, x, defs, "#{path}[#{i}]")) end)
  end

  # Integers from 0 to `limit`, which may be written as floats.
  defp byte_values(items, limit) do
    values = Enum.map(items, &Value.scalar_of/1)

    if Enum.all?(values, &(is_integer(&1) and &1 >= 0 and &1 <= limit)),
      do: {:ok, values},
      else: :error
  end

  defp path_units(units, limit, path) do
    with true <- is_list(units),
         {:ok, values} <- byte_values(proper!(units, path), limit) do
      values
    else
      _ -> fail!(path, "a path's units are integers from 0 to #{limit}")
    end
  end

  defp ok!({:ok, v}, _path), do: v
  defp ok!({:error, message}, path), do: fail!(path, message)

  # A source type with its article, for messages.
  defp article("null"), do: "null"
  defp article(<<c, _::binary>> = type) when c in ~c"aeiou", do: "an " <> type
  defp article(type), do: "a " <> type

  # --- Structs: their own digest under `any`, their fields otherwise ---------------

  defp typed(k, s, defs, path, whole) do
    case resolve(k, defs) do
      "any" -> Encoding.iodata(s, :primary, path, whole)
      _ -> read_plain(k, Map.from_struct(s), defs, path, whole)
    end
  end

  # --- Instants and durations (spec 5.5) ---------------------------------------

  defp time({_tag, ns}, t, _unit, name, _path) when t == name, do: ns

  defp time(v, "number", unit, name, path) do
    if unit == nil, do: fail!(path, "a number for #{name} needs a declared unit")
    exact_nanos(ratio(v), @units[unit], v, unit, path)
  end

  defp time(v, "string", unit, name, path) do
    text = Text.trim(v)

    case {unit, Text.decimal(text)} do
      {unit, {m, e}} when unit != nil ->
        exact_nanos(decimal_ratio(m, e, path), @units[unit], v, unit, path)

      _ ->
        if name == "instant",
          do: ok!(Text.instant(text), path),
          else: ok!(Text.duration(text), path)
    end
  end

  defp time(map, "object", _unit, name, path) do
    names =
      if name == "instant",
        do: ["nanos_since_epoch", "secs_since_epoch"],
        else: ["nanos", "secs"]

    members = object_members(map)

    if Enum.sort(Map.keys(members)) != names,
      do: fail!(path, "expected exactly the members #{inspect(Enum.reverse(names))}")

    [nanos_name, secs_name] = names
    secs = members |> only!(secs_name, path) |> Value.scalar_of()
    nanos = members |> only!(nanos_name, path) |> Value.scalar_of()

    unless is_integer(secs) and is_integer(nanos),
      do: fail!(path, "#{secs_name} and #{nanos_name} must be integers")

    if secs < 0 or nanos < 0 or nanos >= 1_000_000_000,
      do: fail!(path, "#{secs_name} and #{nanos_name} out of range")

    secs * 1_000_000_000 + nanos
  end

  defp time(_v, t, _unit, name, path), do: fail!(path, "#{name} does not accept #{article(t)}")

  # A number as an exact ratio {numerator, denominator}.
  defp ratio(n) when is_integer(n), do: {n, 1}

  defp ratio(x) when is_float(x) do
    <<sign::1, exp::11, frac::52>> = <<x::float-64>>

    {m, e2} =
      if exp == 0, do: {frac, -1074}, else: {frac + Integer.pow(2, 52), exp - 1075}

    m = if sign == 1, do: -m, else: m
    if e2 >= 0, do: {m * Integer.pow(2, e2), 1}, else: {m, Integer.pow(2, -e2)}
  end

  defp decimal_ratio(m, e, path) do
    cond do
      e > @max_digits -> fail!(path, "out of range")
      e >= 0 -> {m * Integer.pow(10, e), 1}
      true -> {m, Integer.pow(10, -e)}
    end
  end

  defp exact_nanos({num, den}, scale, v, unit, path) do
    n = num * scale

    if rem(n, den) == 0,
      do: div(n, den),
      else: fail!(path, "#{inspect(v)} #{unit} is not a whole number of nanoseconds")
  end

  # --- Objects and tagged unions (spec 5.6, 5.8) -------------------------------

  # An object's fields, read from its members: {:list, contributions} with
  # an `order`, else {:map, [{key, value}]} contributions (spec 3.6).
  defp object(o, members, defs, path) do
    # Not a comprehension: its `v = ...` filters would drop nil and false.
    values =
      o["fields"]
      |> Enum.sort()
      |> Enum.flat_map(fn {fname, f} ->
        field_entries(o, fname, f, members, defs, "#{path}.#{fname}")
      end)

    case o do
      %{"order" => order} ->
        by_name = Map.new(values, fn {n, _, v} -> {n, v} end)
        {:list, Enum.map(order, &Map.get(by_name, &1, Value.contribution(Value.null())))}

      _ ->
        {:map, Enum.map(values, fn {_, key, v} -> {Value.contribution(Value.string(key)), v} end)}
    end
  end

  # A field's entries, {name, key, contribution}: none if it is omitted. A
  # missing member is read as nil. A member given more than once has an entry
  # for each value in a map, but a list has one position for it.
  defp field_entries(o, fname, f, members, defs, fpath) do
    given = Map.get(members, fname, [])

    if Map.has_key?(o, "order") and length(given) > 1,
      do:
        fail!(
          fpath,
          "the member #{inspect(fname)} is given more than once, and a list has one position for it"
        )

    given = if given == [], do: [nil], else: given
    Enum.flat_map(given, &field_entry(fname, f, &1, defs, fpath))
  end

  defp field_entry(fname, f, member, defs, fpath) do
    v = read(f["kind"], member, defs, fpath) |> quantize(f)

    if omitted?(v, Map.get(f, "omit", [])),
      do: [],
      else: [{fname, Map.get(f, "rename", fname), Value.contribution(v)}]
  end

  defp encode_object({:list, items}), do: Value.list(items)
  defp encode_object({:map, entries}), do: Value.map(entries)

  defp quantize(v, %{"quantize" => step}),
    do: v |> Value.decoded() |> Quantize.quantize(step) |> Value.scalar()

  defp quantize(v, %{"decimals" => d}),
    do: v |> Value.decoded() |> Quantize.decimals(d) |> Value.scalar()

  defp quantize(v, _f), do: v

  defp omitted?(v, omit) do
    ("none" in omit and Value.null?(v)) or ("empty" in omit and Value.empty?(v))
  end

  defp tagged(t, v, type, defs, path) do
    if Map.get(t, "style", "external") == "external",
      do: external(t, v, type, defs, path),
      else: with_tag(t, v, type, defs, path)
  end

  # A variant's label: its discriminant, or its name.
  defp label(t, vname) do
    var = t["variants"][vname]

    Value.scalar(
      if t["encode_as"] == "int", do: var["discriminant"], else: Map.get(var, "rename", vname)
    )
  end

  defp variant!(t, vname, path) do
    variants = t["variants"]

    if is_binary(vname) and Map.has_key?(variants, vname),
      do: variants[vname],
      else: fail!(path, "unknown variant #{inspect(vname)}")
  end

  # An externally tagged value: a unit variant's name, or an object of one
  # member, a variant's name and its value.
  defp external(t, name, "string", _defs, path) do
    if Map.has_key?(variant!(t, name, path), "kind"),
      do: fail!(path, "variant #{inspect(name)} has a value")

    label(t, name)
  end

  defp external(t, map, "object", defs, path) when map_size(map) == 1 do
    [{key, x}] = Map.to_list(map)
    vname = Value.scalar_of(key)
    var = variant!(t, vname, path)

    unless Map.has_key?(var, "kind"),
      do: fail!(path, "unit variant #{inspect(vname)} has a value")

    value = Value.contribution(read(var["kind"], x, defs, "#{path}.#{vname}"))
    name = Value.contribution(label(t, vname))

    if t["encode_as"] == "int",
      do: Value.list([name, value]),
      else: Value.map([{name, value}])
  end

  defp external(_t, _v, _type, _defs, path),
    do: fail!(path, "an externally tagged value is a string or an object with one member")

  # An internally or adjacently tagged value: an object with a member naming
  # its variant, and the variant's value in its other members or in one.
  defp with_tag(t, v, type, defs, path) do
    tag = t["tag"]
    members = if type == "object", do: object_members(v), else: %{}

    unless type == "object" and Map.has_key?(members, tag),
      do: fail!(path, "expected an object with the member #{inspect(tag)}")

    vname = members |> only!(tag, path) |> Value.scalar_of()
    var = variant!(t, vname, path)
    tag_entry = {Value.contribution(Value.string(tag)), Value.contribution(label(t, vname))}

    cond do
      not Map.has_key?(var, "kind") ->
        Value.map([tag_entry])

      t["style"] == "internal" ->
        %{"object" => o} = resolve(var["kind"], defs)
        {:map, entries} = object(o, Map.delete(members, tag), defs, path)
        Value.map(entries ++ [tag_entry])

      true ->
        adjacent(t["content"], var, members, tag_entry, defs, path)
    end
  end

  defp adjacent(content, var, members, tag_entry, defs, path) do
    unless Map.has_key?(members, content),
      do: fail!(path, "expected the member #{inspect(content)}")

    x = only!(members, content, path)

    Value.map([
      tag_entry,
      {Value.contribution(Value.string(content)),
       Value.contribution(read(var["kind"], x, defs, "#{path}.#{content}"))}
    ])
  end
end
