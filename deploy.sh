#!/bin/sh
set -e
TAG=${1:?태그를 주세요 예: v2}
ACR=acrmeoningreosin
RG=rg-meoningreosin-dev
APP=ca-meoningreosin-api
az acr build --registry $ACR --image meoningreosin-api:$TAG --platform linux/amd64 .
az containerapp update -n $APP -g $RG --image $ACR.azurecr.io/meoningreosin-api:$TAG