# Original Ubuntu jammy-20240227 root filesystem, linux/amd64.
FROM public.ecr.aws/docker/library/ubuntu@sha256:aa772c98400ef833586d1d517d3e8de670f7e712bf581ce6053165081773259d AS bootstrap
ENV DEBIAN_FRONTEND=noninteractive
# Docker fetches the CA package. The shared installer checks its pinned digest.
ADD https://snapshot.ubuntu.com/ubuntu/20240316T070000Z/pool/main/c/ca-certificates/ca-certificates_20230311ubuntu0.22.04.1_all.deb /tmp/plst-build/ca.deb
COPY assets/docker-tool-requirements.txt assets/plot_image/plot-requirements.txt assets/install-image.sh /tmp/plst-build/

FROM bootstrap
RUN /bin/sh /tmp/plst-build/install-image.sh
LABEL org.plst-ae.runtime="gem5-plot-v1"
CMD ["/bin/bash"]
