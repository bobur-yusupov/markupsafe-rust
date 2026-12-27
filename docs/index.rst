.. currentmodule:: markupsafe
.. rst-class:: hide-header

MarkupSafe
==========

.. image:: _static/markupsafe-name.svg
    :align: center
    :height: 200px

MarkupSafe escapes characters so text is safe to use in HTML and XML.
Characters that have special meanings are replaced so that they display
as the actual characters. This mitigates injection attacks, meaning
untrusted user input can safely be displayed on a page.

The :func:`escape` function escapes text and returns a :class:`Markup`
object. The object won't be escaped anymore, but any text that is used
with it will be, ensuring that the result remains safe to use in HTML.

>>> from markupsafe import escape
>>> hello = escape("<em>Hello</em>")
>>> hello
Markup('&lt;em&gt;Hello&lt;/em&gt;')
>>> escape(hello)
Markup('&lt;em&gt;Hello&lt;/em&gt;')
>>> hello + " <strong>World</strong>"
Markup('&lt;em&gt;Hello&lt;/em&gt; &lt;strong&gt;World&lt;/strong&gt;')


Installing
----------

This is a fork of MarkupSafe with an extension written in Rust. It is not on
PyPI, where ``MarkupSafe`` is the original. Download the wheel for your Python
version and platform from the `releases page`_, and install the file using `pip`_:

.. code-block:: text

    pip install ./markupsafe-<version>-<platform>.whl

If there is no wheel for your platform, use the one that ends in
``py3-none-any.whl``. It is slower, but works everywhere.

.. _releases page: https://github.com/bobur-yusupov/markupsafe-rust/releases
.. _pip: https://pip.pypa.io/en/stable/quickstart/


Table of Contents
-----------------

.. toctree::
    :maxdepth: 2

    escaping
    html
    formatting
    license
    changes
