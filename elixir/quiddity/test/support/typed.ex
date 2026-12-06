defmodule Quiddity.Test.Author do
  @moduledoc false
  @derive [Quiddity.Digester, JSON.Encoder]
  defstruct [:name]
  @type t :: %__MODULE__{name: String.t()}
end

defmodule Quiddity.Test.Typed do
  @moduledoc false
  @derive [
    {Quiddity.Digester,
     fields: [tags: [encode_as: :set], price: [decimals: 2], code: [kind: :string]]},
    JSON.Encoder
  ]
  defstruct [:price, :at, :took, :tags, :note, :status, :count, :author, :parent, :meta, :code]

  @type status :: :open | :closed
  @type t :: %__MODULE__{
          price: float(),
          at: DateTime.t(),
          took: Duration.t(),
          tags: [String.t()],
          note: String.t() | nil,
          status: status(),
          count: non_neg_integer(),
          author: Quiddity.Test.Author.t(),
          parent: t() | nil,
          meta: %{optional(String.t()) => term()},
          code: integer()
        }
end

defmodule Quiddity.Test.Shift do
  @moduledoc false
  @derive Quiddity.Digester
  defstruct [:starts, :opens]
  @type t :: %__MODULE__{starts: NaiveDateTime.t(), opens: Time.t()}
end

defmodule Quiddity.Test.Rated do
  @moduledoc false
  @derive Quiddity.Digester
  defstruct [:stars]
  @type t :: %__MODULE__{stars: 1..5}
end
