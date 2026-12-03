# Third-party notices

The MIT license covers original project code/documentation. It does not relicense dependencies, model weights or Oracle materials. Consult upstream licenses for redistribution requirements.

| Component | Upstream source/license |
|---|---|
| Sakila 1.5 | [Oracle documentation](https://dev.mysql.com/doc/sakila/en/), BSD-style three-condition header in the official SQL |
| DataHub Core | [Apache-2.0](https://github.com/datahub-project/datahub/blob/master/LICENSE); the upstream quickstart Compose file in `infra/datahub/upstream/` keeps its upstream ownership |
| MCP Python SDK | [Official SDK license](https://github.com/modelcontextprotocol/python-sdk/blob/main/LICENSE) |
| DataHub MCP server | [Official repository](https://github.com/acryldata/mcp-server-datahub) |
| llama.cpp | [MIT](https://github.com/ggml-org/llama.cpp/blob/master/LICENSE) |
| Qwen3.5-9B (GGUF Q4_K_M) | [Qwen model card](https://huggingface.co/Qwen/Qwen3.5-9B) and [GGUF conversion](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF); revision and SHA-256 pinned in `configs/experiment.toml`; weights downloaded separately |
| Spider evaluation | [Repository](https://github.com/taoyds/spider); `text_to_sql/dataset/complexity.py` re-implements its hardness rules for MySQL |

No model weights or official Sakila SQL files are vendored. Public schema-derived artifacts and reference results originate from Oracle's Sakila sample. Preserve this notice when redistributing those artifacts:

Copyright (c) 2006, 2026, Oracle and/or its affiliates.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
* Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
* Neither the name of Oracle nor the names of its contributors may be used to endorse or promote products derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
