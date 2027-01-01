"""numpy, the library that calculates with a picture's pixels. Kexvyn's files take it from here:  from .numbers import np

For large calculations numpy sets aside 32 MB for each of the processor's threads as soon as it is loaded: about 500 MB
on a computer with 16. Kexvyn's are small, so one thread is enough, and then it is about 10 MB. numpy only looks at this
setting while it loads. It is taken away again after that, so the programs Kexvyn starts don't get it.
"""
import os

SETTING = "OPENBLAS_NUM_THREADS"

if SETTING in os.environ:  # the user's own choice
    import numpy as np
else:
    os.environ[SETTING] = "1"
    import numpy as np
    del os.environ[SETTING]
