"""The adapter contract.

This package ships the contract only -- ``BaseAdapter`` -- and no first-party
adapters. Vendor glue belongs to the consumer: a data source's endpoint routes,
business-code table, response envelope, auth header and vendor defaults are
knowledge that holds for exactly one source, so it does not belong in a generic
library.

Subclass ``BaseAdapter`` in your own project and register the class:

    from darwin_collector.adapters import BaseAdapter
    from my_project.adapters.vendor import VendorAdapter

    manager.register("vendor", VendorAdapter)

Out-of-tree subclasses are first-class: the protected helpers on the base class
(``_run_with_keys`` / ``_cached_client`` / ``_init_key_pool`` / ``_to_dataframe``)
are part of the contract, so key rotation and pagination work the same way.
"""

from .base import BaseAdapter

__all__ = ["BaseAdapter"]
