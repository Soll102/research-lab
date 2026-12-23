"""Fixed dependency smoke only; not a meaningful ML benchmark or generated job."""
import json
import numpy as np
import pandas as pd
import scipy
from scipy import sparse
import sklearn
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error
from threadpoolctl import threadpool_info

frame = pd.DataFrame({'x': [0.0, 1.0, 2.0, 3.0], 'y': [1.0, 3.0, 5.0, 7.0]})
model = LinearRegression(n_jobs=1).fit(frame[['x']], frame['y'])
heldout = pd.DataFrame({'x': [4.0, 5.0]})
prediction = model.predict(heldout)
mse = float(mean_squared_error([9.0, 11.0], prediction))
assert np.allclose(prediction, [9.0, 11.0], atol=1e-10)
assert mse < 1e-20
assert int(sparse.csr_matrix(np.eye(2)).sum()) == 2
pools = [{k: item[k] for k in ('internal_api', 'num_threads')} for item in threadpool_info()]
assert all(item['num_threads'] == 1 for item in pools)
result = {'fixture': 'four-row-y-equals-two-x-plus-one', 'is_benchmark': False,
          'train_rows': 4, 'holdout_rows': 2, 'predictions': prediction.tolist(),
          'slope': float(model.coef_[0]), 'intercept': float(model.intercept_),
          'heldout_mse': mse, 'scipy_sparse_sum': 2, 'threadpools': pools,
          'versions': {'numpy': np.__version__, 'scipy': scipy.__version__,
                       'sklearn': sklearn.__version__, 'pandas': pd.__version__}}
with open('ml_smoke.json', 'w', encoding='utf-8') as stream:
    json.dump(result, stream, indent=2)
print(json.dumps(result, sort_keys=True))
