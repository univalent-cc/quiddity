defmodule Quiddity.UnionTest do
  use ExUnit.Case, async: true

  defmodule Printing do
    use Quiddity.Union,
      style: :internal,
      tag: "kind",
      rename_all: :snake_case,
      variants: [Printing.FirstEdition, Printing.BookClubEdition]
  end

  defmodule Printing.FirstEdition do
    @derive {Quiddity.Digester, variant_of: Printing}
    defstruct []
  end

  defmodule Printing.BookClubEdition do
    @derive {Quiddity.Digester,
             variant_of: Printing, label: "club", identities: [meaning: [except: [:club]]]}
    defstruct [:club]
    @type t :: %__MODULE__{club: String.t()}
  end

  defmodule Copy do
    @derive Quiddity.Digester
    defstruct [:printing]
  end

  test "a variant's value is tagged wherever it is digested (spec 5.11)" do
    assert Quiddity.digest!(%Printing.FirstEdition{}) ==
             Quiddity.digest!(%{"kind" => "first_edition"})

    club = %Printing.BookClubEdition{club: "BOMC"}
    assert Quiddity.digest!(club) == Quiddity.digest!(%{"kind" => "club", "club" => "BOMC"})
    assert Quiddity.digest!(club, :meaning) == Quiddity.digest!(%{"kind" => "club"})

    assert Quiddity.digest!(%Copy{printing: %Printing.FirstEdition{}}) ==
             Quiddity.digest!(%{"printing" => %{"kind" => "first_edition"}})
  end

  test "a union exports as a tagged kind, and so does a variant" do
    doc = Printing |> Quiddity.identity!() |> Quiddity.Identity.to_json()

    assert doc["definitions"]["Printing"]["tagged"] == %{
             "style" => "internal",
             "tag" => "kind",
             "variants" => %{
               "FirstEdition" => %{"rename" => "first_edition"},
               "BookClubEdition" => %{"rename" => "club", "kind" => %{"ref" => "BookClubEdition"}}
             }
           }

    assert Quiddity.identity!(Printing.FirstEdition) == Quiddity.identity!(Printing)
  end

  defmodule Shape do
    use Quiddity.Union, encode_as: :int, variants: [Shape.Dot, Shape.Named, Shape.Pair]
  end

  defmodule Shape.Dot do
    @derive {Quiddity.Digester, variant_of: Shape, label: 5}
    defstruct []
  end

  defmodule Shape.Named do
    @derive {Quiddity.Digester, variant_of: Shape, transparent: true}
    defstruct [:name]
  end

  defmodule Shape.Pair do
    @derive {Quiddity.Digester, variant_of: Shape, encode_as: :list}
    defstruct [:a, :b]
  end

  test "variants with one value, several or none, and integer labels" do
    assert Quiddity.digest!(%Shape.Dot{}) == Quiddity.digest!(5)
    assert Quiddity.digest!(%Shape.Named{name: "x"}) == Quiddity.digest!([6, "x"])
    assert Quiddity.digest!(%Shape.Pair{a: 1, b: 2}) == Quiddity.digest!([7, [1, 2]])
  end

  test "a union's options are checked when it is compiled" do
    for {opts, message} <- [
          {[style: :sideways, variants: [A]], "`style` is"},
          {[variants: []], "`variants` is"},
          {[style: :internal, variants: [A]], "`tag` is given"},
          {[style: :adjacent, tag: "t", variants: [A]], "`content` is given"},
          {[style: :adjacent, tag: "t", content: "t", variants: [A]], "must differ"},
          {[style: :untagged, encode_as: :int, variants: [A]], "no integer labels"},
          {[encode_as: :list, variants: [A]], "`encode_as` is"},
          {[sideways: true, variants: [A]], "unknown option"}
        ] do
      assert_raise ArgumentError, ~r/#{message}/, fn -> Quiddity.Union.config!(Bad, opts) end
    end
  end

  defmodule Kind do
    use Quiddity.Union, style: :internal, tag: "type", variants: [Kind.Text, Kind.Typed]
  end

  defmodule Kind.Text do
    @derive {Quiddity.Digester, variant_of: Kind, transparent: true}
    defstruct [:text]
  end

  defmodule Kind.Typed do
    @derive {Quiddity.Digester, variant_of: Kind}
    defstruct [:type]
  end

  test "an internally tagged variant has fields, none of them the tag" do
    assert_raise Quiddity.Error, ~r/internally tagged/, fn ->
      Quiddity.digest!(%Kind.Text{text: "x"})
    end

    assert_raise Quiddity.Error, ~r/its union's tag/, fn ->
      Quiddity.digest!(%Kind.Typed{type: "x"})
    end
  end

  test "a variant's options are checked when it is compiled" do
    for {opts, message} <- [
          {[transparent: true], "`transparent` needs one field"},
          {[transparent: true, encode_as: :list], "cannot be combined"},
          {[variant_of: "Shape"], "`variant_of` names"},
          {[label: ""], "`label` is"}
        ] do
      code = """
      defmodule BadVariant#{System.unique_integer([:positive])} do
        @derive {Quiddity.Digester, #{inspect(opts)}}
        defstruct [:a, :b]
      end
      """

      error = assert_raise ArgumentError, fn -> Code.eval_string(code) end
      assert Exception.message(error) =~ message
    end
  end
end
