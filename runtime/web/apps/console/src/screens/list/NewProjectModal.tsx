import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { Button, Modal } from "@eggie/ui";
import { useCurrentAgent } from "../../agents/queries";
import { ApiError } from "../../api/client";
import { useCreateProject } from "../../projects/queries";
import { slugify } from "../../projects/slugify";
import { ProjectNameField } from "../ProjectNameField";
import { WhatNext } from "./WhatNext";

export function NewProjectModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [name, setName] = useState("");
  const create = useCreateProject();
  const navigate = useNavigate();
  const slug = slugify(name);
  const formId = useId();
  const agent = useCurrentAgent({ poll: false });

  const close = () => {
    setName("");
    create.reset();
    onClose();
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!slug || create.isPending) return;
    create.mutate(name, {
      onSuccess: (created) => {
        close();
        navigate(`/p/${encodeURIComponent(created.id)}`);
      },
    });
  };

  const error = create.error
    ? create.error instanceof ApiError && create.error.code === "project_exists"
      ? `There's already a project called ${slug}.`
      : create.error.message
    : undefined;

  return (
    <Modal
      open={open}
      onClose={close}
      title="New project"
      footer={
        <>
          <Button variant="ghost" onClick={close}>Cancel</Button>
          <Button type="submit" form={formId} variant="primary" iconRight="chevron-right" disabled={!slug || create.isPending}>
            Make the folder
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit}>
        <ProjectNameField
          label="Name"
          value={name}
          onChange={(value) => {
            setName(value);
            if (create.isError) create.reset();
          }}
          preview={(slug) => <>Folder: <strong>~/projects/{slug}</strong></>}
          error={error}
        />
      </form>
      <WhatNext
        agent={agent.name}
        first="Makes an empty folder for it"
        middle="Builds it. You start it with one prompt we write for you."
      />
    </Modal>
  );
}
