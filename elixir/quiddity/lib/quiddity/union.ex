defmodule Quiddity.Union do
  @moduledoc """
  A tagged union (spec 5.11): a module that names its variants, each a
  struct deriving `Quiddity.Digester` with `variant_of:` naming the union.

      defmodule Shape do
        use Quiddity.Union, style: :adjacent, tag: "type", content: "data",
          variants: [Shape.Point, Shape.Circle]
      end

      defmodule Shape.Point do
        @derive {Quiddity.Digester, variant_of: Shape}
        defstruct []
      end

      defmodule Shape.Circle do
        @derive {Quiddity.Digester, variant_of: Shape}
        defstruct [:radius]
      end

  A variant's value is tagged wherever it is digested:
  `%Shape.Circle{radius: 3}` digests as `%{"type" => "Circle", "data" =>
  %{"radius" => 3}}`. A struct without fields is a unit variant, one with
  `transparent: true` holds its one field's value, one with
  `encode_as: :list` the list of its fields' values, and any other its
  fields.

  ## Options

    * `:variants` - the variants' modules, in order.
    * `:style` - `:external` (the default, `%{label => value}`), `:internal`
      (the variant's fields with `tag => label`), `:adjacent`
      (`%{tag => label, content => value}`) or `:untagged` (the value
      alone), as spec 5.8 writes them.
    * `:tag`, `:content` - the members holding the label and the value.
    * `:encode_as` - `:int` labels variants by discriminant rather than by
      name (`:string`, the default).
    * `:rename_all` - the case convention of the variants' names, which
      are their modules' last segments.
    * `:domain` - the domain of a variant's digests at the top level.

  A variant's label is its name in that convention, or its derive's
  `label:`; with `encode_as: :int`, its `label:` or one more than the
  previous variant's, the first being 0.

  `Quiddity.identity/2` exports the union, and a variant, as a tagged kind.
  """

  alias Quiddity.{Encoding, Identity, Value}

  @options [:variants, :style, :tag, :content, :encode_as, :rename_all, :domain]

  defmacro __using__(opts) do
    config = config!(__CALLER__.module, Macro.expand_literals(opts, __CALLER__))

    quote do
      @doc false
      def __quiddity__(:union), do: unquote(Macro.escape(config))
      def __quiddity__({:domain, _identity}), do: unquote(config.domain)
      def __quiddity__({:identity, name}), do: Quiddity.Union.export!(__MODULE__, name)
    end
  end

  @doc false
  def config!(module, opts) do
    for {k, _} <- opts, k not in @options, do: fail!(module, "unknown option #{inspect(k)}")

    config = %{
      module: module,
      variants: Keyword.get(opts, :variants, []),
      style: Keyword.get(opts, :style, :external),
      tag: opts[:tag],
      content: opts[:content],
      encode_as: Keyword.get(opts, :encode_as, :string),
      rename_all: opts[:rename_all],
      domain: opts[:domain]
    }

    case Enum.find(checks(config), fn {failed, _} -> failed end) do
      {_, message} -> fail!(module, message)
      nil -> config |> Map.delete(:encode_as) |> Map.put(:int_labels, config.encode_as == :int)
    end
  end

  # What a union's options MUST satisfy (spec 5.11), each with the message if
  # they do not.
  defp checks(%{style: style, tag: tag, content: content, variants: variants} = c) do
    [
      {style not in [:external, :internal, :adjacent, :untagged],
       "`style` is :external, :internal, :adjacent or :untagged"},
      {not is_list(variants) or variants == [] or not Enum.all?(variants, &is_atom/1),
       "`variants` is a non-empty list of the variants' modules"},
      {tag != nil != style in [:internal, :adjacent],
       "`tag` is given for internal and adjacent tagging, and only for them"},
      {content != nil != (style == :adjacent),
       "`content` is given for adjacent tagging, and only for it"},
      {Enum.any?([tag, content], &(&1 != nil and not (is_binary(&1) and &1 != ""))),
       "`tag` and `content` are non-empty strings"},
      {content != nil and content == tag, "`content` and `tag` must differ"},
      {c.encode_as not in [:string, :int], "`encode_as` is :string or :int"},
      {style == :untagged and c.encode_as == :int,
       "an untagged union has no labels, so no integer labels"}
    ]
  end

  defp fail!(module, message),
    do: raise(ArgumentError, "invalid use Quiddity.Union in #{inspect(module)}: #{message}")

  @doc false
  # A variant's label (spec 5.11): its discriminant with integer labels, or
  # its own label, or its name in the union's convention.
  def label(variant, %{int_labels: true, variants: variants}) do
    Enum.reduce_while(variants, 0, fn v, n ->
      n = own_label(v) || n
      if v == variant, do: {:halt, n}, else: {:cont, n + 1}
    end)
  end

  def label(variant, union), do: own_label(variant) || rename(name(variant), union.rename_all)

  defp own_label(variant), do: Map.get(variant.__quiddity__(:config), :label)

  # A variant's name: its module's last segment.
  defp name(variant), do: variant |> Module.split() |> List.last()

  @doc false
  # A PascalCase name in another case convention, as serde renames
  # variants: each upper-case letter begins a word.
  def rename(name, rule) when rule in [nil, :pascal_case], do: name
  def rename(name, :lowercase), do: String.downcase(name)
  def rename(name, :uppercase), do: String.upcase(name)

  def rename(<<first::utf8, rest::binary>>, :camel_case),
    do: String.downcase(<<first::utf8>>) <> rest

  def rename(name, rule) do
    snake =
      name
      |> String.replace(~r/(?<!^)(\p{Lu})/u, "_\\1")
      |> String.downcase()

    case rule do
      :snake_case -> snake
      :screaming_snake_case -> String.upcase(snake)
      :kebab_case -> String.replace(snake, "_", "-")
      :screaming_kebab_case -> snake |> String.replace("_", "-") |> String.upcase()
    end
  end

  @doc false
  # Encodes a variant's value in its union's style (spec 5.11, 5.8): `own`
  # encodes its own value, and `entries` gives its fields' entries.
  def encode(enc, variant, config, own, entries) do
    union = config.variant_of.__quiddity__(:union)
    label = label(variant, union)
    label_value = if is_integer(label), do: Value.int(label), else: Value.string(label)

    if config.unit,
      do: unit(enc, union, label, label_value),
      else: tagged(enc, union.style, union, label_value, {variant, config, own, entries})
  end

  # A unit variant: its label alone, in its style.
  defp unit(enc, %{style: :untagged}, _label, _label_value), do: Encoding.put_null(enc)
  defp unit(enc, %{style: :external}, label, _label_value), do: put_label(enc, label)
  defp unit(enc, union, _label, label_value), do: Encoding.put_map(enc, [tag(union, label_value)])

  defp tagged(enc, :untagged, _union, _label_value, {_, _, own, _}), do: own.(enc)

  defp tagged(enc, :external, %{int_labels: true}, label_value, {_, _, own, _}),
    do: Encoding.put_list(enc, [Value.contribution(label_value), content(own)])

  defp tagged(enc, :external, _union, label_value, {_, _, own, _}),
    do: Encoding.put_map(enc, [{Value.contribution(label_value), content(own)}])

  defp tagged(enc, :adjacent, union, label_value, {_, _, own, _}) do
    content_key = Value.contribution(Value.string(union.content))
    Encoding.put_map(enc, [tag(union, label_value), {content_key, content(own)}])
  end

  defp tagged(enc, :internal, union, label_value, {variant, config, _own, entries}) do
    if config.transparent or config.as_list do
      raise %Quiddity.Error{
        path: "$",
        message:
          "#{inspect(variant)} is a variant of the internally tagged union " <>
            "#{inspect(config.variant_of)}, so it has fields: a struct variant, or a unit variant"
      }
    end

    found = entries.()
    {tag_key, _} = tag = tag(union, label_value)

    if Enum.any?(found, &(elem(&1, 0) == tag_key)) do
      raise %Quiddity.Error{
        path: "$",
        message:
          "#{inspect(variant)} has a field with the key #{inspect(union.tag)}, its union's tag"
      }
    end

    Encoding.put_map(enc, [tag | found])
  end

  defp put_label(enc, label) when is_integer(label), do: Encoding.put_int(enc, label)
  defp put_label(enc, label), do: Encoding.put(enc, Value.string(label), :string)

  defp tag(union, label_value),
    do: {Value.contribution(Value.string(union.tag)), Value.contribution(label_value)}

  defp content(own), do: Encoding.new("$") |> own.() |> Map.fetch!(:out) |> Value.contribution()

  @doc false
  # The union's identity under its identity `name` (spec 5.11).
  def export!(module, name) do
    union = module.__quiddity__(:union)

    variants =
      Enum.map(union.variants, fn v ->
        config = v.__quiddity__(:config)
        {v, config, variant_kind(v, config, name)}
      end)

    kind =
      if union.style == :untagged do
        {:union, Enum.map(variants, fn {_, _, k} -> k || :null end)}
      else
        tagged =
          Enum.map(variants, fn {v, _config, k} ->
            label = label(v, union)

            opts =
              cond do
                union.int_labels -> [discriminant: label]
                label != name(v) -> [rename: label]
                true -> []
              end

            {name(v), Identity.variant(k, opts)}
          end)

        opts =
          [style: union.style, tag: union.tag, content: union.content]
          |> Enum.reject(fn {_, x} -> x == nil end)

        opts = if union.int_labels, do: [{:encode_as, :int} | opts], else: opts
        {:tagged, tagged, opts}
      end

    kind
    |> Identity.new!(domain: union.domain)
    |> Identity.named(module |> Module.split() |> List.last())
  end

  # A variant's kind: none for a unit variant, its field's for one with
  # `transparent`, a tuple of its fields' for a list, and an object for any
  # other.
  defp variant_kind(_v, %{unit: true}, _name), do: nil

  defp variant_kind(v, config, name) do
    own = Quiddity.Derive.export_own!(v, name)

    cond do
      config.transparent -> %{Identity.__transparent__(own, v) | domain: nil}
      config.as_list -> {:tuple, Identity.__field_kinds__(own)}
      true -> own
    end
  end
end
