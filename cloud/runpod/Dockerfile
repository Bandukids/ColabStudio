FROM runpod/worker-comfyui:5.11.0-base
# Download only during image build. Do not pass credentials or mount the desktop data directory.
RUN set -eu; cd /comfyui/models; mkdir -p diffusion_models text_encoders vae; \
    url=https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files; \
    for file in diffusion_models/z_image_turbo_int8_convrot.safetensors text_encoders/qwen_3_4b_fp8_mixed.safetensors vae/ae.safetensors; do \
      wget -q --tries=4 --timeout=90 -O "$file" "$url/$file"; \
    done; \
    echo "be517ebd47c912a5626a588e1aeea43e6be4a43c0cdcd2b48a2a780d9f358635  diffusion_models/z_image_turbo_int8_convrot.safetensors" | sha256sum -c -; \
    echo "72450b19758172c5a7273cf7de729d1c17e7f434a104a00167624cba94f68f15  text_encoders/qwen_3_4b_fp8_mixed.safetensors" | sha256sum -c -; \
    echo "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38  vae/ae.safetensors" | sha256sum -c -
