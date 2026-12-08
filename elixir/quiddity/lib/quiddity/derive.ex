defmodule Quiddity.Derive do
  @moduledoc false
  # The derived implementation of Quiddity.Digester: its options are checked
  # and resolved per identity when the struct is compiled, and encode/3 is
  # the shared code every derived implementation calls.

  alias Quiddity.{Encoder, Encoding, Value}

  @type_options [
    :only,
    :except,
    :domain,
    :rename_all,
    :encode_as,
    :fields,
    :identities,
    :transparent,
    :variant_of,
    :label
  ]
  @identity_options [:only, :except, :fields]
  @field_options [
    :skip,
    :rename,
    :omit_nil,
    :omit_empty,
    :quantize,
    :decimals,
    :encode_as,
    :identity,
    :flatten,
    :kind
  ]
  @rules [
    :camel_case,
    :pascal_case,
    :snake_case,
    :kebab_case,
    :screaming_snake_case,
    :screaming_kebab_case,
    :lowercase,
    :uppercase
  ]

  @doc false
  def config!(module, fields, opts) do
    opts = if opts == [], do: [], else: opts
    check_keys!(module, opts, @type_options, "option")
    domain = domain!(module, Keyword.get(opts, :domain))
    rule = rename_all!(module, Keyword.get(opts, :rename_all))
    as_list = as_list!(module, Keyword.get(opts, :encode_as, :map))
    base_fields = Keyword.get(opts, :fields, [])
    check_fields!(module, fields, base_fields)
    identities = Keyword.get(opts, :identities, [])

    if Keyword.has_key?(identities, :primary) do
      fail!(module, "the primary identity is configured at the top level, not under `identities`")
    end

    primary = resolve!(module, fields, rule, Keyword.take(opts, [:only, :except]), base_fields)

    resolved =
      Enum.reduce(identities, %{primary: primary}, fn {name, id_opts}, acc ->
        check_keys!(module, id_opts, @identity_options, "identity option")
        own_fields = Keyword.get(id_opts, :fields, [])
        check_fields!(module, fields, own_fields)
        selection = Keyword.take(id_opts, [:only, :except])
        selection = if selection == [], do: Keyword.take(opts, [:only, :except]), else: selection
        merged = merge_fields(base_fields, own_fields)
        Map.put(acc, name, resolve!(module, fields, rule, selection, merged))
      end)

    if as_list, do: check_list_fields!(module, resolved)
    transparent = Keyword.get(opts, :transparent, false) == true
    if transparent, do: check_transparent!(module, resolved, as_list)

    %{
      module: module,
      domain: domain,
      identities: resolved,
      as_list: as_list,
      transparent: transparent,
      unit: fields == [],
      variant_of: variant_of!(module, opts[:variant_of]),
      label: label!(module, opts[:label])
    }
  end

  # A transparent struct is the value of its one field (spec 5.11).
  defp check_transparent!(module, resolved, as_list) do
    if as_list, do: fail!(module, "`transparent` and `encode_as: :list` cannot be combined")

    for {name, entries} <- resolved, length(entries) != 1 do
      fail!(
        module,
        "`transparent` needs one field under #{inspect(name)}, not #{length(entries)}"
      )
    end
  end

  defp variant_of!(_module, nil), do: nil
  defp variant_of!(_module, union) when is_atom(union), do: union
  defp variant_of!(module, _), do: fail!(module, "`variant_of` names a union's module")

  defp label!(_module, label) when label == nil or (is_binary(label) and label != ""), do: label
  defp label!(_module, label) when is_integer(label), do: label
  defp label!(module, _), do: fail!(module, "`label` is a non-empty string or an integer")

  defp domain!(_module, nil), do: nil
  defp domain!(_module, domain) when is_binary(domain) and domain != "", do: domain
  defp domain!(module, _), do: fail!(module, "`domain` must be a non-empty string")

  defp rename_all!(_module, rule) when rule == nil or rule in @rules, do: rule

  defp rename_all!(module, _),
    do: fail!(module, "`rename_all` must be one of #{inspect(@rules)}")

  # A struct is a map of its fields' keys and values, or, with
  # `encode_as: :list`, the list of its fields' values in the order they are
  # declared in, as an object kind with `order` is (spec 5.6).
  defp as_list!(_module, :map), do: false
  defp as_list!(_module, :list), do: true

  defp as_list!(module, other),
    do: fail!(module, "a struct's `encode_as` must be `:map` or `:list`, not #{inspect(other)}")

  # A list has a place for every field: none can be left out.
  defp check_list_fields!(module, resolved) do
    for {_name, entries} <- resolved,
        %{field: field, opts: opts} <- entries,
        o <- [:omit_nil, :omit_empty, :flatten],
        opts[o],
        do:
          fail!(
            module,
            "field #{inspect(field)}: `#{o}` applies only to a struct encoded as a map, " <>
              "not with `encode_as: :list`, whose list has a place for every field"
          )
  end

  defp merge_fields(base, own) do
    Enum.reduce(own, base, fn {name, field_opts}, acc ->
      Keyword.update(acc, name, field_opts, &Keyword.merge(&1, field_opts))
    end)
  end

  defp resolve!(module, fields, rule, selection, field_opts) do
    entries =
      for field <- select!(module, fields, selection),
          opts = Keyword.get(field_opts, field, []),
          not Keyword.get(opts, :skip, false) do
        check_field!(module, field, opts)
        key = Keyword.get(opts, :rename) || rename(Atom.to_string(field), rule)
        %{field: field, key: key, opts: opts}
      end

    keys = entries |> Enum.reject(& &1.opts[:flatten]) |> Enum.map(& &1.key)

    case keys -- Enum.uniq(keys) do
      [] -> entries
      [dup | _] -> fail!(module, "two fields have the key #{inspect(dup)}")
    end
  end

  # The fields `only` or `except` selects.
  defp select!(module, fields, selection) do
    for {_, names} <- selection,
        name <- List.wrap(names),
        name not in fields,
        do: fail!(module, "#{inspect(name)} in `only` or `except` is not a field")

    case selection do
      [only: only] -> Enum.filter(fields, &(&1 in only))
      [except: except] -> Enum.reject(fields, &(&1 in except))
      [] -> fields
      _ -> fail!(module, "`only` and `except` cannot be combined")
    end
  end

  defp check_field!(module, field, opts) do
    check_rounding!(module, field, opts)
    check_encode_as!(module, field, opts)
    kind = opts[:kind]
    if self_contained?(kind), do: check_kind!(module, field, kind, opts)

    if opts[:flatten] &&
         Enum.any?([:rename, :omit_nil, :omit_empty, :quantize, :decimals, :encode_as], &opts[&1]),
       do: fail!(module, "`flatten` cannot be combined with options for a field's key or value")

    case opts[:rename] do
      r when r in [nil, false] or (is_binary(r) and r != "") -> :ok
      _ -> fail!(module, "`rename` must be a non-empty string")
    end
  end

  defp check_rounding!(module, field, opts) do
    {q, d} = {opts[:quantize], opts[:decimals]}

    if q != nil and d != nil,
      do: fail!(module, "field #{inspect(field)} has quantize or decimals, not both")

    if q && not (is_integer(q) and q >= 1),
      do: fail!(module, "`quantize` must be a positive integer")

    if d && not (is_integer(d) and d in -300..300),
      do: fail!(module, "`decimals` must be an integer from -300 to 300")
  end

  defp check_encode_as!(module, field, opts) do
    if opts[:encode_as] not in [nil, false, :set],
      do: fail!(module, "a field's `encode_as` must be `:set`")

    if opts[:encode_as] == :set and (opts[:quantize] || opts[:decimals]),
      do:
        fail!(
          module,
          "field #{inspect(field)}: a set cannot be rounded, so `encode_as: :set` " <>
            "cannot be combined with `quantize` or `decimals`"
        )
  end

  # A declared kind that names no other module is checked when the struct is
  # compiled, by the rules an exported identity is checked by (spec 5.9).
  defp check_kind!(module, field, kind, opts) do
    if opts[:encode_as] == :set and not match?({:list, _}, kind) and kind != :any do
      fail!(
        module,
        "field #{inspect(field)}: `encode_as: :set` needs a list kind, not #{inspect(kind)}"
      )
    end

    case Quiddity.Identity.new({:object, [{field, exported_field(kind, opts)}]}) do
      {:ok, _} -> :ok
      {:error, e} -> fail!(module, "field #{inspect(field)}: #{e.message}")
    end
  end

  defp self_contained?(k)
       when k in [:null, :bool, :integer, :number, :string, :uuid, :path, :any] or
              k in [:bytes, :instant, :duration],
       do: true

  defp self_contained?({k, opts}) when k in [:bytes, :instant, :duration],
    do: Keyword.keyword?(opts)

  defp self_contained?({k, item}) when k in [:list, :set, :optional], do: self_contained?(item)
  defp self_contained?(_), do: false

  defp check_fields!(module, fields, field_opts) do
    unless Keyword.keyword?(field_opts),
      do: fail!(module, "`fields` must be a keyword list of field names and options")

    for {name, opts} <- field_opts do
      unless name in fields, do: fail!(module, "#{inspect(name)} is not a field")
      check_keys!(module, opts, @field_options, "option for field #{inspect(name)}")
    end
  end

  defp check_keys!(module, opts, allowed, what) do
    unless Keyword.keyword?(opts), do: fail!(module, "expected a keyword list of #{what}s")

    case Keyword.keys(opts) -- allowed do
      [] ->
        :ok

      [k | _] ->
        fail!(module, "unknown #{what} #{inspect(k)}; expected one of #{inspect(allowed)}")
    end
  end

  defp fail!(module, message),
    do:
      raise(ArgumentError, "invalid @derive Quiddity.Digester for #{inspect(module)}: #{message}")

  @doc false
  def encode(struct, identity, %{identities: identities, module: module} = config, enc) do
    entries =
      case identities do
        %{^identity => entries} ->
          entries

        _ ->
          raise %Quiddity.Error{
            path: "$",
            message: "#{inspect(module)} has no identity #{inspect(identity)}"
          }
      end

    fields =
      Enum.map(entries, fn %{field: name, key: key, opts: opts} ->
        raw = Map.fetch!(struct, name)
        {key, opts, &Encoder.value(&1, raw, opts[:identity] || :primary)}
      end)

    own = fn enc ->
      cond do
        Map.get(config, :as_list, false) -> encode_list(enc, fields)
        Map.get(config, :transparent, false) -> encode_one(enc, hd(fields))
        true -> encode_fields(enc, module, fields, "struct")
      end
    end

    case Map.get(config, :variant_of) do
      nil ->
        own.(enc)

      _union ->
        entries = fn -> field_entries(module, fields, "struct") end
        Quiddity.Union.encode(enc, module, config, own, entries)
    end
  end

  # A transparent struct: its one field's value, as the field is encoded,
  # and under the encoder's own setting (a flattened field's) if the field
  # has none.
  defp encode_one(enc, {key, opts, encode}) do
    case setting(opts, "struct") do
      nil ->
        encode.(enc)

      field_setting ->
        out = Encoding.new("$", field_setting) |> encode.() |> Map.fetch!(:out)
        Encoding.put_encoded(enc, out)
    end
  rescue
    e in Quiddity.Error -> reraise %{e | path: nest("$." <> key, e.path)}, __STACKTRACE__
  end

  # The struct as the list of its fields' values, in the order they are
  # declared in, each as its contribution (spec 3.6).
  defp encode_list(enc, fields) do
    items =
      fields
      |> Enum.with_index()
      |> Enum.map(fn {{_key, opts, encode}, i} ->
        try do
          enc = Encoding.new("$", setting(opts, "struct")) |> encode.()
          Value.contribution(enc.out)
        rescue
          e in Quiddity.Error -> reraise %{e | path: nest("$[#{i}]", e.path)}, __STACKTRACE__
        end
      end)

    Encoding.put(enc, Value.list(items), :list)
  end

  @doc false
  # A variant is a value of its union's type, in its union's domain.
  def domain(%{domain: nil, variant_of: union}) when union != nil,
    do: union.__quiddity__({:domain, :primary})

  def domain(%{domain: domain}), do: domain

  @doc false
  # The struct's exported identity: a variant's is its union's, and a
  # transparent struct's its field's kind.
  def export!(module, name) do
    config = config_of!(module)

    cond do
      Map.get(config, :variant_of) ->
        Quiddity.Union.export!(config.variant_of, name)

      Map.get(config, :transparent, false) ->
        Quiddity.Identity.__transparent__(export_own!(module, name), module)

      true ->
        export_own!(module, name)
    end
  end

  @doc false
  # The identity of the struct's own value, as a map or a list.
  def export_own!(module, name) do
    config = config_of!(module)

    entries =
      case config.identities do
        %{^name => entries} ->
          entries

        _ ->
          raise %Quiddity.Error{
            path: "$",
            message: "#{inspect(module)} has no identity #{inspect(name)}"
          }
      end

    exporting = Process.get(:quiddity_exporting, [])
    names = Process.get(:quiddity_export_names, %{})
    def_name = definition_name(module, name, names)
    Process.put(:quiddity_exporting, [module | exporting])
    Process.put(:quiddity_export_names, Map.put(names, def_name, {module, name}))

    try do
      # A field's nested structs are read under its `identity:`.
      nested = Map.new(entries, &{&1.field, &1.opts[:identity] || :primary})
      kinds = Quiddity.Typespec.field_kinds(module, nested)
      fields = Enum.flat_map(entries, &export_field!(module, &1, kinds))

      {:object, fields, as_list: Map.get(config, :as_list, false)}
      |> Quiddity.Identity.new!(domain: config.domain)
      |> Quiddity.Identity.named(def_name)
    after
      Process.put(:quiddity_exporting, exporting)

      # The names are those of one export, the outermost.
      if exporting == [], do: Process.delete(:quiddity_export_names)
    end
  end

  # A definition's name, as Rust and Python name theirs (spec 6.8): the
  # struct's name, followed by `/` and the identity's name if it is not the
  # primary identity; a struct whose name another struct in the same export
  # has is told apart by its module path.
  defp definition_name(module, identity, names) do
    suffix = if identity == :primary, do: "", else: "/#{identity}"
    short = (module |> Module.split() |> List.last()) <> suffix

    case names do
      %{^short => other} when other != {module, identity} -> inspect(module) <> suffix
      _ -> short
    end
  end

  defp config_of!(module) do
    if Code.ensure_loaded?(module) and function_exported?(module, :__quiddity__, 1),
      do: module.__quiddity__(:config),
      else:
        raise(%Quiddity.Error{
          path: "$",
          message: "#{inspect(module)} does not derive Quiddity.Digester"
        })
  end

  # A field's exported fields: its own, or those a flattened struct adds
  # (spec 5.11).
  defp export_field!(module, %{field: field, key: key, opts: opts}, typespec_kinds) do
    # A declared `kind:`, else the struct's typespec, else :any.
    kind = export_kind(opts[:kind] || Map.get(typespec_kinds, field, :any), opts)

    if opts[:flatten],
      do: flattened_fields!(module, key, kind),
      else: [own_field!(module, field, key, kind, opts)]
  end

  # Only a struct encoded as a map, not optional, has members that an object
  # kind can describe; a map or a struct that may be nil has any or none.
  defp flattened_fields!(module, key, kind) do
    case Quiddity.Identity.__flattened_fields__(kind) do
      {:ok, fields} ->
        fields

      :error ->
        raise %Quiddity.Error{
          path: "$.#{key}",
          message:
            "#{inspect(module)}: a flattened field can be exported only if it is a struct " <>
              "encoded as a map, not nil: an object kind cannot describe the members of a map"
        }
    end
  end

  defp own_field!(module, field, key, kind, opts) do
    if kind == :any and (opts[:quantize] || opts[:decimals]) do
      raise %Quiddity.Error{
        path: "$.#{key}",
        message:
          "#{inspect(module)}: the field #{inspect(field)} is rounded, so its kind cannot be " <>
            "exported as any; declare it with `kind:` or in the struct's @type t"
      }
    end

    {key, exported_field(kind, opts)}
  end

  # A field's exported form, from its kind and its options.
  defp exported_field(kind, opts) do
    kind =
      case {opts[:encode_as], kind} do
        {:set, {:list, item}} -> {:set, item}
        {:set, :any} -> {:set, :any}
        _ -> kind
      end

    field_opts =
      [
        omit_empty: opts[:omit_empty],
        optional: opts[:omit_nil] && !opts[:omit_empty],
        quantize: opts[:quantize],
        decimals: opts[:decimals]
      ]
      |> Enum.reject(fn {_, v} -> v in [nil, false] end)

    Quiddity.Identity.field(kind, field_opts)
  end

  # A field's declared kind; a module deriving Quiddity.Digester stands for
  # its own exported identity.
  defp export_kind(:recursive, _opts), do: :recursive

  defp export_kind(kind, opts) when is_atom(kind) do
    if Code.ensure_loaded?(kind) and function_exported?(kind, :__quiddity__, 1),
      do: Quiddity.identity!(kind, Keyword.get(opts, :identity, :primary)),
      else: kind
  end

  defp export_kind(kind, _opts), do: kind

  @doc false
  # Encodes a struct's map: each field is {key, opts, encode}, `encode`
  # encoding the field's value with the encoder it is given, and `opts` its
  # settings (omit_nil, omit_empty, quantize, decimals, encode_as, flatten).
  # Shared with AshQuiddity, whose records are encoded alike; `what` names the
  # kind of value a flattened field may also be.
  def encode_fields(enc, module, fields, what),
    do: Encoding.put_map(enc, field_entries(module, fields, what))

  # The entries of a struct's map, each its key's and value's contributions
  # (spec 3.6), checked for a key written twice.
  defp field_entries(module, fields, what) do
    entries = Enum.flat_map(fields, &field(&1, what))
    keys = Enum.map(entries, &elem(&1, 0))

    case keys -- Enum.uniq(keys) do
      [] ->
        entries

      [dup | _] ->
        raise %Quiddity.Error{
          path: "$",
          message:
            "the key #{key_text(dup, fields)} appears twice while digesting " <>
              "#{inspect(module)}: a flattened field has a member with the same name as " <>
              "another field"
        }
    end
  end

  # A repeated key, given as its contribution, as text for the message: the
  # name of the field it is, if it is one; otherwise the key read back, or,
  # if it is long, its digest.
  defp key_text(dup, fields) do
    case Enum.find(fields, fn {key, _, _} -> Value.contribution(Value.string(key)) == dup end) do
      {key, _, _} ->
        inspect(key)

      nil ->
        case dup do
          <<digest::binary-32, 0x22>> ->
            "with digest sha256:" <> Base.encode16(digest, case: :lower)

          _ ->
            inspect(Value.decoded(dup))
        end
    end
  end

  defp field({key, opts, encode}, what) do
    path = "$." <> key

    try do
      enc = Encoding.new("$", setting(opts, what)) |> encode.()
      value = enc.out

      cond do
        opts[:flatten] -> enc.entries
        opts[:omit_nil] && Value.null?(value) -> []
        opts[:omit_empty] && (Value.null?(value) or Value.empty?(value)) -> []
        true -> [{Value.contribution(Value.string(key)), Value.contribution(value)}]
      end
    rescue
      e in Quiddity.Error -> reraise %{e | path: nest(path, e.path)}, __STACKTRACE__
    end
  end

  # The setting a field's value is encoded under (Quiddity.Encoding.new/2).
  defp setting(opts, what) do
    cond do
      opts[:flatten] ->
        {:flatten, what}

      opts[:encode_as] == :set ->
        :set

      step = opts[:quantize] ->
        {:quantize, step}

      d = opts[:decimals] ->
        {:decimals, d}

      true ->
        nil
    end
  end

  defp nest(prefix, "$" <> rest), do: prefix <> rest
  defp nest(prefix, _), do: prefix

  # Case conventions, from a snake_case field name, as serde's rename_all.
  @doc false
  def rename(name, nil), do: name
  def rename(name, :snake_case), do: name
  def rename(name, :lowercase), do: name
  def rename(name, :uppercase), do: String.upcase(name)
  def rename(name, :screaming_snake_case), do: String.upcase(name)
  def rename(name, :kebab_case), do: String.replace(name, "_", "-")
  def rename(name, :screaming_kebab_case), do: name |> String.upcase() |> String.replace("_", "-")

  def rename(name, :pascal_case),
    do: name |> String.split("_") |> Enum.map_join(&upcase_first/1)

  def rename(name, :camel_case) do
    case rename(name, :pascal_case) do
      "" -> ""
      <<first::utf8, rest::binary>> -> String.downcase(<<first::utf8>>) <> rest
    end
  end

  defp upcase_first(""), do: ""
  defp upcase_first(<<first::utf8, rest::binary>>), do: String.upcase(<<first::utf8>>) <> rest
end
