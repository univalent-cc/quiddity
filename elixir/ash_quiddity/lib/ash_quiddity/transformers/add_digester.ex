defmodule AshQuiddity.Transformers.AddDigester do
  @moduledoc false
  # Implements Quiddity.Digester for the resource's records, and gives the
  # resource module the hook Quiddity reads domains and identities through.
  use Spark.Dsl.Transformer

  @impl true
  def transform(dsl_state) do
    {:ok,
     Spark.Dsl.Transformer.eval(
       dsl_state,
       [],
       quote do
         @doc false
         def __quiddity__({:domain, _identity}), do: AshQuiddity.Info.domain(__MODULE__)
         def __quiddity__({:identity, name}), do: AshQuiddity.Export.identity!(__MODULE__, name)

         defimpl Quiddity.Digester do
           def identities,
             do: [:primary | Enum.map(AshQuiddity.Info.identities(@for), & &1.name)]

           @doc false
           def __quiddity_implementation__, do: true

           def encode(record, identity, encoder),
             do: AshQuiddity.Encode.record(encoder, record, identity)
         end
       end
     )}
  end
end
