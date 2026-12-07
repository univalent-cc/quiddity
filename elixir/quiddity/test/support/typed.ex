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

defmodule Quiddity.Test.Edition do
  @moduledoc false
  @derive {Quiddity.Digester, identities: [short: [fields: [printing: [skip: true]]]]}
  defstruct [:isbn, :printing]
  @type t :: %__MODULE__{isbn: String.t(), printing: integer()}
end

defmodule Quiddity.Test.Shelf do
  @moduledoc false
  @derive {Quiddity.Digester,
           identities: [
             meaning: [
               fields: [one: [identity: :short], many: [identity: :short], by: [identity: :short]]
             ]
           ]}
  defstruct [:one, :many, :by, :maybe]

  @type t :: %__MODULE__{
          one: Quiddity.Test.Edition.t(),
          many: [Quiddity.Test.Edition.t()],
          by: %{optional(String.t()) => Quiddity.Test.Edition.t()},
          maybe: Quiddity.Test.Edition.t() | nil
        }
end

defmodule Quiddity.Test.Other.Edition do
  @moduledoc false
  @derive Quiddity.Digester
  defstruct [:code]
  @type t :: %__MODULE__{code: integer()}
end

defmodule Quiddity.Test.TwoEditions do
  @moduledoc false
  @derive Quiddity.Digester
  defstruct [:mine, :theirs]
  @type t :: %__MODULE__{mine: Quiddity.Test.Edition.t(), theirs: Quiddity.Test.Other.Edition.t()}
end
