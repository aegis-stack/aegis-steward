"""What Overseer samples for its live charts (``app.core.series``). Adding
one is an entry here: a name and an async read returning a ``Sample``
(numbers by series name, and the reading whole for the views that show
it); it runs at its ``interval`` while someone watches and its
``idle_interval`` otherwise.
"""

from app.components.inference import inference_engine_class
from app.components.inference.sampler import EMBEDDINGS, ENGINE_METRICS, HEARING, SPEECH
from app.components.inference.sampler import HOST as INFERENCE_HOST
from app.components.inference.sampler import SAMPLER as INFERENCE
from app.core import embeddings_server, hearing_server, speech_server
from app.core.config import settings
from app.services.system import ui_resources, ui_runtime
from app.services.system.redis_keys import KEYSPACE
from app.services.system.ui_worker import QUEUES

SAMPLERS = [
    ui_runtime.CONTAINERS,
    ui_resources.HOST,
    # Only where a chat model, speech, hearing or embeddings server is set:
    # with none, each would read nothing.
    *([INFERENCE] if inference_engine_class().SERVES else []),
    *([ENGINE_METRICS] if inference_engine_class().METRICS else []),
    *([SPEECH] if speech_server.reach(settings) else []),
    *([HEARING] if hearing_server.reach(settings) else []),
    *([EMBEDDINGS] if embeddings_server.reach(settings) else []),
    KEYSPACE,
    QUEUES,
]

# Pages whose server can run outside Docker, by the component that owns it
# (``ui_runtime.host_of``).
HOSTS = {
    **({"inference": INFERENCE_HOST} if inference_engine_class().SERVES else {}),
}
