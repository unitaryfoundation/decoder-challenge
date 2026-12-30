from pathlib import Path
from sp_reference import Reference, PARAMS
from sp_routed_arbiter import RoutedArbiterDecoder

decoder = RoutedArbiterDecoder(Path(__file__).with_name("r1.safetensors"), Reference, PARAMS)
