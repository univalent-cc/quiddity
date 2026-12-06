defmodule AshQuiddity.Encode do
  @moduledoc false
  # A record encoded under one of its resource's identities, as the derived
  # Quiddity.Digester encodes a struct.

  alias Quiddity.Encoder

  def record(enc, %{__struct__: resource} = record, identity) do
    fields =
      resource
      |> AshQuiddity.Info.entries!(identity)
      |> Enum.map(fn %{name: name, key: key, settings: s} = entry ->
        {key, s, &field(&1, Map.get(record, name), name, entry)}
      end)

    Quiddity.Derive.encode_fields(enc, resource, fields, "record")
  end

  defp field(_enc, %Ash.NotLoaded{}, name, _entry) do
    raise %Quiddity.Error{
      path: "$",
      message: "#{inspect(name)} is not loaded; a digest covers it, so load or select it first"
    }
  end

  defp field(_enc, %Ash.ForbiddenField{}, name, _entry) do
    raise %Quiddity.Error{
      path: "$",
      message:
        "#{inspect(name)} is forbidden to this actor; a digest covering it cannot be computed"
    }
  end

  defp field(enc, raw, _name, entry), do: value(enc, raw, entry)

  defp value(enc, nil, _entry), do: Encoder.null(enc)

  defp value(enc, raw, %{field: %Ash.Resource.Relationships.HasMany{}, settings: s}),
    do: records(enc, raw, s)

  defp value(enc, raw, %{field: %Ash.Resource.Relationships.ManyToMany{}, settings: s}),
    do: records(enc, raw, s)

  defp value(enc, raw, %{field: %{__struct__: rel}, settings: s})
       when rel in [Ash.Resource.Relationships.HasOne, Ash.Resource.Relationships.BelongsTo],
       do: record(enc, raw, s[:identity] || :primary)

  defp value(enc, raw, %{type: type, constraints: constraints, settings: s}),
    do: typed(enc, raw, type, constraints, s[:identity] || :primary)

  defp records(enc, list, s) do
    identity = s[:identity] || :primary

    Encoder.list(enc, fn l ->
      Enum.reduce(list, l, fn r, l -> Encoder.item_with(l, &record(&1, r, identity)) end)
    end)
  end

  @doc false
  # A value of an Ash type: a record of an embedded resource under its own
  # identity, an array item by item, anything else as its JSON-safe form
  # (Ash.Type.dump_to_embedded/3) read as Quiddity reads Elixir values.
  def typed(enc, nil, _type, _constraints, _identity), do: Encoder.null(enc)

  # A duration dumps to ISO 8601 text; it is digested as a duration (spec 2.6).
  def typed(enc, %Duration{} = raw, _type, _constraints, _identity), do: Encoder.value(enc, raw)

  def typed(enc, %{__struct__: module} = raw, type, constraints, identity) do
    if Ash.Resource.Info.resource?(module),
      do: record(enc, raw, identity),
      else: dumped(enc, raw, type, constraints)
  end

  def typed(enc, list, {:array, type}, constraints, identity) when is_list(list) do
    items = Keyword.get(constraints, :items, [])

    Encoder.list(enc, fn l ->
      Enum.reduce(list, l, fn x, l ->
        Encoder.item_with(l, &typed(&1, x, type, items, identity))
      end)
    end)
  end

  def typed(enc, raw, type, constraints, _identity), do: dumped(enc, raw, type, constraints)

  defp dumped(enc, raw, type, constraints) do
    case safe_dump(type, raw, constraints) do
      {:ok, dumped} -> Encoder.value(enc, dumped)
      _ -> Encoder.value(enc, raw)
    end
  end

  defp safe_dump(nil, _raw, _constraints), do: :error

  defp safe_dump(type, raw, constraints) do
    Ash.Type.dump_to_embedded(type, raw, constraints)
  rescue
    _ -> :error
  end
end
